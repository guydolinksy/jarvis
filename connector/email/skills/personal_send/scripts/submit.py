"""One SMTP submission per verified send grant."""
from contextlib import ExitStack, suppress
from datetime import UTC, datetime
from email.errors import HeaderParseError

from skills.mailbox import mailbox
from skills.personal_send.scripts.freshness import verify
from smtp_adapter import plain_message, submit_once


def rejection(code):
    return (403, {"error": "forbidden"}) if 500 <= code < 600 else (503, {"error": "unavailable"})


def send_authorized(payload, context, identity):
    if identity not in ("me", "assistant") or payload.get("as") != identity or payload.get("allow_send") is not True:
        return 403, {"error": "forbidden"}
    config, credentials = payload["config"], payload["credentials"]
    if (set(config) != {"smtp_host", "smtp_port", "username", "imap_host", "imap_port"}
            or set(credentials) != {"password", "imap_password"}):
        return 403, {"error": "forbidden"}
    password = credentials["password"]
    if any(not isinstance(p, str) or not p.strip() or not p.isascii() or not p.isprintable()
           for p in credentials.values()):
        return 403, {"error": "forbidden"}

    host, port = config["smtp_host"], config["smtp_port"]
    if not isinstance(host, str) or not host or type(port) is not int or not 1 <= port <= 65535:
        return 422, {"error": "invalid"}
    try:
        at = datetime.fromisoformat(payload["at"])
        if at.tzinfo is None or at > datetime.now(UTC):
            raise ValueError("Invalid send timestamp")
        sender = mailbox(config["username"])
        recipient = mailbox(payload["channel"])
        message_id, content = plain_message(sender, recipient, payload["text"])
    except (AttributeError, ValueError, TypeError, HeaderParseError):
        return 422, {"error": "invalid"}

    stack = ExitStack()
    freshness = "unavailable"

    def before_data():
        nonlocal freshness
        freshness = verify(stack, config, credentials["imap_password"], recipient.addr_spec, at, context)
        return freshness == "fresh"

    try:
        stage, code = submit_once(host, port, sender.addr_spec, password, recipient.addr_spec,
                                  content, context, before_data=before_data)
    finally:
        # A late logout failure cannot change an SMTP acceptance.
        with suppress(Exception):
            stack.close()
    if stage == "check":
        if freshness == "stale":
            return 409, {"error": "stale"}
        return 424, {"error": "freshness_unavailable"}
    if stage == "auth":
        if code is None:
            return 501, {"error": "unsupported"}
        return 403, {"error": "forbidden"}
    if stage == "data":
        if code == 250:
            return 200, {"message_id": message_id}
        if code is None or not 400 <= code < 600:
            return 502, {"error": "uncertain"}
    if code is None:
        return 503, {"error": "unavailable"}
    return rejection(code)
