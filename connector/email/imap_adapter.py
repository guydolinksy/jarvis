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


def sent_folder(inbox):
    folders = []
    for row in checked(inbox.list()):
        match = re.fullmatch(rb'\(([^()]*)\) (?:NIL|"[^"]*") ("(?:[^"\\]|\\.)*"|[^ "\r\n]+)', row)
        if not match:
            raise ValueError("Unsupported mailbox listing")
        flags = match[1].lower().split()
        if b"\\sent" in flags and b"\\noselect" not in flags:
            name = match[2].decode("ascii")
            if name.startswith('"'):
                name = re.sub(r"\\(.)", r"\1", name[1:-1])
            if not name.isprintable() or not name or name.upper() == "INBOX":
                raise ValueError("Invalid Sent mailbox")
            folders.append(inbox._quote(name))
    if len(folders) != 1:
        raise ValueError("Ambiguous Sent mailbox")
    return folders[0]


def select_snapshot(inbox, folder):
    rows = checked(inbox.select(folder, readonly=True))
    if len(rows) != 1 or not rows[0].isdigit():
        raise ValueError("Invalid mailbox count")
    return (number(inbox.response("UIDVALIDITY")[1][0]),
            number(inbox.response("UIDNEXT")[1][0]), int(rows[0]))


def recent_uids(inbox, since, snapshot):
    _, next_uid, count = snapshot
    result = checked(inbox.uid("SEARCH", None, "SINCE", since))
    if len(result) != 1 or not isinstance(result[0], bytes):
        raise ValueError("Missing date search results")
    uids = [number(value) for value in result[0].split()]
    if len(uids) > count or len(set(uids)) != len(uids) or any(uid >= next_uid for uid in uids):
        raise ValueError("Inconsistent date search")
    return uids


def delivery_headers(inbox, uid):
    fields = "FROM TO CC BCC"
    rows = checked(inbox.uid("FETCH", str(uid),
                             f"(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS ({fields})])"))
    literals = [row for row in rows if isinstance(row, tuple)]
    metadata = b" ".join(row[0] if isinstance(row, tuple) else row for row in rows if row)
    dates = re.findall(rb'\bINTERNALDATE "([^"]+)"', metadata, re.I)
    marker = re.search(rb"BODY\[HEADER\.FIELDS \(([^)]+)\)\] \{(\d+)\}$", literals[0][0], re.I) if literals else None
    if (len(literals) != 1 or len(dates) != 1
            or re.findall(rb"\bUID (\d+)\b", metadata, re.I) != [str(uid).encode()]
            or not marker or set(marker[1].upper().split()) != set(fields.encode().split())
            or int(marker[2]) != len(literals[0][1])
            or not literals[0][1].endswith(b"\r\n\r\n")):
        raise ValueError("Incomplete delivery metadata")
    return dates[0].decode("ascii"), literals[0][1]


def delivery_dates(inbox, uids):
    """Read dates in bounded batches and require one response per requested UID."""
    for offset in range(0, len(uids), 100):
        batch = uids[offset:offset + 100]
        pending = set(batch)
        rows = checked(inbox.uid("FETCH", ",".join(map(str, batch)), "(UID INTERNALDATE)"))
        for row in rows:
            ids = re.findall(rb"\bUID (\d+)\b", row, re.I)
            dates = re.findall(rb'\bINTERNALDATE "([^"]+)"', row, re.I)
            if len(ids) != 1 or len(dates) != 1 or number(ids[0]) not in pending:
                raise ValueError("Invalid delivery date response")
            uid = number(ids[0])
            pending.remove(uid)
            yield uid, dates[0].decode("ascii")
        if pending:
            raise ValueError("Missing delivery dates")
