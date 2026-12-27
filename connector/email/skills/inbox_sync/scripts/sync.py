"""Advance scoped INBOX progress only through acknowledged pages."""
import hashlib
import json
import time

from imap_adapter import fetch, open_inbox, search_page
from messages import extract
from skills.mailbox import mailbox
from transport import MAX_MESSAGE


def make_record(raw, uid, scope, validity):
    if raw is None:
        return None
    try:
        headers, content = extract(raw)
    except Exception:
        # A malformed message must not permanently stall subsequent mail.
        print("Email skipped because MIME extraction failed")
        return None
    if not content:
        return None
    return dict(record_id=f"{scope}:INBOX:{validity}:{uid}", operation="upsert", content=content,
                provenance=dict(mailbox="INBOX", uidvalidity=validity, uid=uid, headers=headers,
                                possibly_truncated=len(raw) == MAX_MESSAGE))


def sync(config, previous, password, update, context):
    username = config["username"]
    mailbox(username)
    if not password or not password.isascii() or not password.isprintable():
        raise ValueError("Invalid app password")
    scope = hashlib.sha256(json.dumps([config["config_id"], config["imap_host"],
                                       config["imap_port"], username]).encode()).hexdigest()
    deadline = time.monotonic() + 150
    with open_inbox(config["imap_host"], config["imap_port"], username, password, context) as selected:
        inbox, validity, next_uid = selected
        end = next_uid - 1
        last = 0
        if previous.get("scope") == scope and previous.get("uidvalidity") == validity:
            last = previous["last_uid"]
            if type(last) is not int or not 0 <= last <= end:
                raise ValueError("Invalid IMAP checkpoint")
        saved = last
        records = []

        def flush():
            nonlocal saved
            cursor = dict(scope=scope, uidvalidity=validity, last_uid=last)
            update("page", checkpoint=cursor, records=records, page_id=f"{scope}:{validity}:{last}")
            saved = last
            records.clear()

        remaining = 100
        for _ in range(32):
            if last >= end or not remaining or time.monotonic() >= deadline:
                break
            upper = min(end, last + 8192)
            for uid in search_page(inbox, last + 1, upper):
                if not remaining or time.monotonic() >= deadline:
                    break
                record = make_record(fetch(inbox, uid), uid, scope, validity)
                if record:
                    records.append(record)
                remaining -= 1
                last = uid
                if len(records) >= 5 or last - saved >= 8192:
                    flush()
            else:
                last = upper
        if saved != last or previous.get("scope") != scope or previous.get("uidvalidity") != validity:
            flush()
