"""Read-only IMAP selection, bounded UID search and single-literal fetch."""
from contextlib import contextmanager
import re

from transport import Inbox, MAX_MESSAGE


def checked(response):
    status, data = response
    if status != "OK":
        raise ConnectionError("IMAP command failed")
    return data


def number(value):
    if not value or not re.fullmatch(rb"[1-9][0-9]{0,9}", value) or int(value) > 0xffffffff:
        raise ValueError("Invalid IMAP counter")
    return int(value)


def fetch(inbox, uid):
    rows = checked(inbox.uid("FETCH", str(uid), f"(UID BODY.PEEK[]<0.{MAX_MESSAGE}>)"))
    if rows == [None]:
        return None  # Expunged between SEARCH and FETCH.
    literals = [row for row in rows if isinstance(row, tuple)]
    # Servers may place the UID attribute after the literal.
    meta = b" ".join(row[0] if isinstance(row, tuple) else row for row in rows if row)
    if (len(literals) != 1 or re.findall(rb"\bUID (\d+)\b", meta, re.I) != [str(uid).encode()]
            or not re.search(rb"BODY\[\](?:<0>)? \{\d+\}$", literals[0][0], re.I)):
        raise ValueError("Mismatched IMAP response")
    return literals[0][1]


@contextmanager
def open_inbox(host, port, username, password, context):
    with Inbox(host, port, ssl_context=context, timeout=15) as inbox:
        inbox.login(inbox._quote(username), password)
        checked(inbox.select("INBOX", readonly=True))
        validity = number(inbox.response("UIDVALIDITY")[1][0])
        next_uid = number(inbox.response("UIDNEXT")[1][0])
        yield inbox, validity, next_uid


def search_page(inbox, first, upper):
    if not 1 <= first <= upper or upper - first >= 8192:
        raise ValueError("Invalid UID range")
    result = checked(inbox.uid("SEARCH", None, "UID", f"{first}:{upper}"))
    if len(result) != 1 or not isinstance(result[0], bytes):
        raise ValueError("Missing UID search result")
    uids = sorted({number(item) for item in result[0].split()})
    if uids and (uids[0] < first or uids[-1] > upper):
        raise ValueError("Out-of-range UID")
    return uids
