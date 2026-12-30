"""Verify both directions of the peer's mail across every subject and thread."""
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesHeaderParser
import re
import time

from imap_adapter import (delivery_dates, delivery_headers, open_inbox, recent_uids,
                          select_snapshot, sent_folder)
from skills.mailbox import mailbox


def addresses(message, field):
    headers = message.get_all(field, [])
    if len(headers) > 1 or any(header.defects for header in headers):
        raise ValueError("Ambiguous mailbox header")
    return [mailbox(a.addr_spec).addr_spec.casefold() for header in headers for a in header.addresses]


def matches(raw, owner, peer, sent):
    message = BytesHeaderParser(policy=policy.default).parsebytes(raw)
    senders = addresses(message, "From")
    if message.defects or len(senders) != 1:
        raise ValueError("Unknown sender")
    if sent and senders[0] != owner:
        raise ValueError("Sent mailbox identity mismatch")
    if senders[0] != owner:
        return senders[0] == peer
    recipients = [address for key in ("To", "Cc", "Bcc") for address in addresses(message, key)]
    if not recipients:
        raise ValueError("Unknown recipient")
    return peer in recipients


def verify(stack, config, password, recipient, at, context):
    deadline = time.monotonic() + 15
    username = config["username"]
    inbox, validity, next_uid = stack.enter_context(open_inbox(
        config["imap_host"], config["imap_port"], username, password, context))
    sent = sent_folder(inbox)
    # SINCE compares calendar dates without zones. Include the preceding UTC
    # day and compare every candidate's actual INTERNALDATE with its own offset.
    since = (at.astimezone(UTC) - timedelta(days=1)).strftime("%d-%b-%Y")
    snapshots = {}
    ambiguous = False
    for folder in (sent, "INBOX"):
        snapshot = select_snapshot(inbox, folder)
        if folder == "INBOX" and snapshot[:2] != (validity, next_uid):
            raise ValueError("Mailbox changed during verification")
        snapshots[folder] = snapshot
        uids = recent_uids(inbox, since, snapshot)
        for uid, date in delivery_dates(inbox, uids):
            if time.monotonic() >= deadline:
                raise TimeoutError
            if not re.fullmatch(r"[ 0-9]\d-[A-Za-z]{3}-\d{4} \d\d:\d\d:\d\d [+-]\d{4}", date):
                raise ValueError("Unknown delivery precision")
            instant = datetime.strptime(date, "%d-%b-%Y %H:%M:%S %z")
            if instant + timedelta(seconds=1) <= at:
                continue
            actual, raw = delivery_headers(inbox, uid)
            if actual != date:
                raise ValueError("Delivery date changed")
            if matches(raw, username.casefold(), recipient.casefold(), folder == sent):
                if instant > at:
                    return "stale"
                ambiguous = True
    # No safe ordering within a shared second. Also reject arrivals, expunges
    # and UID resets during the scan rather than authorizing a partial view.
    if ambiguous or any(select_snapshot(inbox, key) != value for key, value in snapshots.items()):
        return "unavailable"
    return "fresh" if time.monotonic() < deadline else "unavailable"
