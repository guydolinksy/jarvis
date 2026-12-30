"""Turn authenticated mail from one service inbox into a leased page."""
import re

from imap_adapter import fetch, open_inbox, search_page
from messages import parse_mail
from skills.mailbox import mailbox, checked_id, checked_references
from transport import MAX_MESSAGE


HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.I | re.ASCII)
BLOCKED = {
    "auto-submitted", "precedence", "x-auto-response-suppress", "x-autoreply",
    "x-autorespond", "x-loop", "x-beenthere", "mailing-list", "errors-to",
    "x-failed-recipients", "feedback-id", "return-receipt-to",
    "disposition-notification-to", "bcc", "cc",
}


def validate_host(host):
    if len(host) > 253 or not all(HOST.fullmatch(label) for label in host.split(".")):
        raise ValueError("Invalid authentication server")


def authenticated(message, trusted, domain):
    # Only the first result at the receiving boundary may establish trust.
    raw = next((v for k, v in message.raw_items() if k.lower() == "authentication-results"), "")
    if not raw.isascii() or len(raw) > 8192:
        return False
    # Semicolons in a quoted property or comment cannot start a result.
    depth = 0
    quoted = escaped = False
    result = []
    for char in raw.lower():
        if escaped:
            escaped = False
        elif char == "\\":
            if not (depth or quoted):
                return False
            escaped = True
        elif char == '"' and not depth:
            quoted = not quoted
            result.append('"')
        elif quoted:
            continue
        elif char == "(":
            depth += 1
            result.append(" ")
        elif char == ")":
            depth -= 1
            if depth < 0:
                return False
        elif not depth:
            result.append(char)
    server, *methods = "".join(result).split(";")
    if depth or quoted or escaped or server.strip() != trusted.lower():
        return False
    dmarc = [m.strip() for m in methods if re.match(r"\s*dmarc\b", m)]
    return len(dmarc) == 1 and bool(re.fullmatch(
        r"dmarc\s*=\s*pass\s+header\.from\s*=\s*" + re.escape(domain.lower()), dmarc[0]))


def single(message, name):
    values = message.get_all(name, [])
    if len(values) != 1 or values[0].defects:
        raise ValueError("Missing or ambiguous mail header")
    return values[0]


def address(message, name):
    header = single(message, name)
    if len(header.addresses) != 1 or any(group.display_name is not None for group in header.groups):
        raise ValueError("Expected one mailbox")
    return mailbox(header.addresses[0].addr_spec).addr_spec.casefold()


def inbound(raw, uid, username, trusted):
    if not raw or len(raw) >= MAX_MESSAGE or b"\x00" in raw:
        return None
    message, body = parse_mail(raw)
    body = body[:50000]
    if (not body.strip() or any(p.defects or p.get_content_type() in {
            "multipart/report", "message/delivery-status", "message/disposition-notification",
            "message/feedback-report", "message/global-delivery-status"} for p in message.walk())
            or any(k.lower() in BLOCKED or k.lower().startswith(("list-", "resent-"))
                   for k in message.keys())):
        return None
    sender = address(message, "From")
    local, domain = sender.rsplit("@", 1)
    validate_host(domain)
    if (sender == username or address(message, "To") != username
            or local.split("+")[0] in {"mailer-daemon", "postmaster", "noreply", "no-reply", "bounce", "bounces"}
            or not authenticated(message, trusted, domain)):
        return None
    for key in ("Sender", "Reply-To"):
        if key in message and address(message, key) != sender:
            return None
    for key in ("Delivered-To", "X-Original-To", "Envelope-To"):
        if key in message and str(single(message, key)).strip().casefold() != username:
            return None
    if "Return-Path" in message:
        path = str(single(message, "Return-Path")).strip()
        if not path.startswith("<") or not path.endswith(">") or mailbox(path[1:-1]).addr_spec.casefold() == username:
            return None
    subject = str(single(message, "Subject")) if "Subject" in message else ""
    if (not subject.isprintable() or len(subject) > 998
            or re.match(r"(?i)^(auto(mat(ic|ed))?[- ]?(reply|response)|out of office|undeliverable|delivery status notification)\b", subject)):
        return None
    parent = checked_id(str(single(message, "In-Reply-To")).strip()) if "In-Reply-To" in message else None
    refs = str(single(message, "References")).split() if "References" in message else []
    if len(refs) > 100:
        return None
    return dict(uid=uid, sender=sender, message_id=checked_id(str(single(message, "Message-ID")).strip()),
                subject=subject, text=body, in_reply_to=parent, references=checked_references(refs))


def receive(config, previous, password, update, context):
    username = mailbox(config["username"]).addr_spec
    trusted = config["trusted_authserv_id"]
    validate_host(trusted)
    if not password.strip() or not password.isascii() or not password.isprintable():
        raise ValueError("Invalid IMAP credential")
    if previous is not None and (
            set(previous) != {"uidvalidity", "last_uid"}
            or type(previous["uidvalidity"]) is not int or not 1 <= previous["uidvalidity"] <= 0xffffffff
            or type(previous["last_uid"]) is not int or not 0 <= previous["last_uid"] <= 0xffffffff):
        raise ValueError("Invalid service inbox checkpoint")
    messages = []
    with open_inbox(config["imap_host"], config["imap_port"], username, password, context) as selected:
        inbox, validity, next_uid = selected
        last = next_uid - 1
        if previous is not None and previous["uidvalidity"] == validity:
            last = previous["last_uid"]
            if last >= next_uid:
                raise ValueError("Service mailbox UID regressed")
            if last + 1 < next_uid:
                upper = min(next_uid - 1, last + 8192)
                uids = search_page(inbox, last + 1, upper)
                for uid in uids[:20]:
                    raw = fetch(inbox, uid)
                    if raw is None:
                        raise ConnectionError("Service message disappeared")
                    try:
                        item = inbound(raw, uid, username.casefold(), trusted)
                    except Exception:
                        # Invalid MIME or identity evidence is never a turn.
                        item = None
                    if item:
                        messages.append(item)
                    last = uid
                if len(uids) <= 20:
                    last = upper
        update("page", checkpoint=dict(uidvalidity=validity, last_uid=last), messages=messages)
