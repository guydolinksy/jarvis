"""One personal SMTP submission per verified send grant."""
from email.errors import HeaderParseError

from skills.mailbox import mailbox
from smtp_adapter import plain_message, submit_once


def rejection(code):
    return (403, {"error": "forbidden"}) if 500 <= code < 600 else (503, {"error": "unavailable"})


def send_as_user(payload, context):
    if payload.get("allow_send") is not True:
        return 403, {"error": "forbidden"}
    config, credentials = payload["config"], payload["credentials"]
    if set(config) != {"smtp_host", "smtp_port", "username"} or set(credentials) != {"password"}:
        return 403, {"error": "forbidden"}
    password = credentials["password"]
    if not isinstance(password, str) or not password.strip() or not password.isascii() or not password.isprintable():
        return 403, {"error": "forbidden"}

    host, port = config["smtp_host"], config["smtp_port"]
    if not isinstance(host, str) or not host or type(port) is not int or not 1 <= port <= 65535:
        return 422, {"error": "invalid"}
    try:
        sender = mailbox(config["username"])
        recipient = mailbox(payload["channel"])
        message_id, content = plain_message(sender, recipient, payload["text"])
    except (AttributeError, ValueError, TypeError, HeaderParseError):
        return 422, {"error": "invalid"}

    stage, code = submit_once(host, port, sender.addr_spec, password, recipient.addr_spec, content, context)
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
