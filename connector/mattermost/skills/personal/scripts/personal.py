"""Authorize, check freshness and confirm one explicit Mattermost post."""
from datetime import UTC, datetime, timedelta
import re

from skills.directory.scripts.directory import eligible_channel
from transport import RejectedRequest, Session, identifier, origin


def send_as_user(payload):
    """BE verifies the owner and current site binding. Recheck native access here."""
    config = payload["config"]
    token = payload["credentials"].get("token")
    if (payload["as"] != "me" or payload.get("allow_send") is not True
            or config.get("config_id") != payload["config_id"]
            or not isinstance(config.get("identity"), str) or not config["identity"].strip()
            or not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token)
            or not config.get("user_id")):
        return 403, {"error": "forbidden"}
    try:
        base = origin(config["base_url"])
        user = identifier(config["user_id"])
        channel = identifier(payload["channel"])
        channels = config["channel_ids"]
        if not isinstance(channels, list) or channel not in channels:
            return 403, {"error": "forbidden"}
    except (KeyError, TypeError, ValueError, AttributeError):
        return 422, {"error": "invalid"}
    return send(payload, Session(base, token), user, channel)


def send_as_assistant(payload, config):
    try:
        channel = identifier(payload["channel"])
    except ValueError:
        return 422, {"error": "invalid"}
    try:
        session = config["session"]
        user = identifier(config["user_id"])
        if payload["as"] != "assistant" or session.site != config["instance"]:
            return 403, {"error": "forbidden"}
    except (KeyError, ValueError, AttributeError):
        return 403, {"error": "forbidden"}
    return send(payload, session, user, channel)


def is_member(session, channel, user):
    member = session.member(channel, user, pinned=True)
    return member["channel_id"] == channel and member["user_id"] == user


def service_destination(session, destination, user):
    if not eligible_channel(destination):
        return False
    if destination["type"] != "D":
        return True
    pair = [identifier(part) for part in destination["name"].split("__")]
    if len(set(pair)) != 2 or len(pair) != 2 or pair != sorted(pair) or user not in pair:
        return False
    peer = next(item for item in pair if item != user)
    return is_member(session, destination["id"], peer)


def stale(session, destination, at):
    # Native create_at values are integer milliseconds. Avoid float rounding.
    elapsed = datetime.fromisoformat(at) - datetime(1970, 1, 1, tzinfo=UTC)
    cutoff = elapsed // timedelta(milliseconds=1)
    channel = destination["id"]
    page = session.latest_posts(channel)
    order, posts = page["order"], page["posts"]
    if (not isinstance(order, list) or not isinstance(posts, dict)
            or len(set(order)) != len(order)):
        raise ValueError("Incomplete channel head")

    # The uncollapsed first page is newest first. Subsequent pages are older
    # than its last post. The map can also contain roots outside the order.
    for key, post in posts.items():
        stamp = post["create_at"]
        if (identifier(key) != post["id"] or post["channel_id"] != channel
                or type(stamp) is not int or stamp <= 0):
            raise ValueError("Invalid channel history")
        if stamp > cutoff:
            return True
    stamps = [posts[key]["create_at"] for key in order]
    last = destination["last_post_at"]
    roots = {posts[key].get("root_id") for key in order}
    if (page["next_post_id"] != "" or page.get("has_next", False) is not False
            or posts.keys() - set(order) - roots
            or type(last) is not int or last < 0 or stamps != sorted(stamps, reverse=True)
            or (not stamps and (posts or page["prev_post_id"]))
            or last > (stamps[0] if stamps else 0)):
        raise ValueError("Inconsistent channel head")
    if stamps and stamps[0] == cutoff and elapsed.microseconds % 1000:
        raise ValueError("Sub-millisecond ordering unavailable")
    return False


def send(payload, session, user, channel):
    forbidden = 403, {"error": "forbidden"}
    try:
        account = session.account(pinned=True)
        if (account.get("id") != user or account.get("delete_at") != 0
                or account.get("remote_id") or (payload["as"] == "me" and account.get("is_bot"))):
            return forbidden
        destination = session.channel(channel, pinned=True)
        if (destination.get("id") != channel or destination.get("delete_at") != 0
                or not is_member(session, channel, user)
                or (payload["as"] == "assistant" and not service_destination(session, destination, user))):
            return forbidden
    except RejectedRequest:
        return forbidden
    except Exception:
        return 503, {"error": "unavailable"}

    try:
        if stale(session, destination, payload["at"]):
            return 409, {"error": "stale"}
    except Exception:
        return 424, {"error": "freshness_unavailable"}

    try:
        post = session.publish({"channel_id": channel, "message": payload["text"]}, pinned=True)
        if post["user_id"] != user or post["channel_id"] != channel or post["message"] != payload["text"]:
            return 502, {"error": "uncertain"}
        return 200, {"message_id": identifier(post["id"])}
    except RejectedRequest:
        return forbidden
    except Exception:
        return 502, {"error": "uncertain"}
