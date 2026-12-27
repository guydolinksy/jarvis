"""Authorize and confirm a single personal post."""
import re

from transport import RejectedRequest, Session, identifier, origin


def send_as_user(payload):
    """BE verifies the owner and current site binding. Recheck native access here."""
    config = payload["config"]
    token = payload["credentials"].get("token")
    forbidden = 403, {"error": "forbidden"}
    if (payload.get("allow_send") is not True or config.get("config_id") != payload["config_id"]
            or not isinstance(config.get("identity"), str) or not config["identity"].strip()
            or not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token)
            or not config.get("user_id")):
        return forbidden
    try:
        base = origin(config["base_url"])
        user = identifier(config["user_id"])
        channel = identifier(payload["channel"])
        channels = config["channel_ids"]
        if not isinstance(channels, list) or channel not in channels:
            return forbidden
    except (KeyError, TypeError, ValueError, AttributeError):
        return 422, {"error": "invalid"}

    submitting = False
    try:
        session = Session(base, token)
        account = session.account(pinned=True)
        if (account.get("id") != user or account.get("delete_at") != 0
                or account.get("is_bot") or account.get("remote_id")):
            return forbidden
        destination = session.channel(channel, pinned=True)
        if destination.get("id") != channel or destination.get("delete_at") != 0:
            return forbidden
        member = session.member(channel, user, pinned=True)
        if member.get("channel_id") != channel or member.get("user_id") != user:
            return forbidden
        submitting = True
        post = session.publish({"channel_id": channel, "message": payload["text"]}, pinned=True)
        if post["user_id"] != user or post["channel_id"] != channel:
            return 502, {"error": "uncertain"}
        return 200, {"message_id": identifier(post["id"])}
    except RejectedRequest:
        return forbidden
    except Exception:
        if submitting:
            return 502, {"error": "uncertain"}
        return 503, {"error": "unavailable"}
