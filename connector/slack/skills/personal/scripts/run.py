"""Explicit Slack sends under a verified personal or service identity."""
import asyncio
import re

from adapter.web import InvalidJob, post_plain, send_lookup, slack_time, timestamp

FORBIDDEN = 403, {"error": "forbidden"}
UNCERTAIN = 502, {"error": "uncertain"}
UNAVAILABLE = 503, {"error": "unavailable"}
NO_HISTORY = 424, {"error": "freshness_unavailable"}


async def messages(slack, channel, *, root=None, **params):
    method = "conversations.history"
    if root is not None:
        method = "conversations.replies"
        params["ts"] = root
    seen = set()
    while True:
        page = await send_lookup(slack, method, channel=channel, limit=100, **params)
        if (page.get("is_limited", False) is not False or page.get("warning")
                or not isinstance(page["messages"], list)
                or type(page.get("has_more", False)) is not bool):
            raise InvalidJob
        for message in page["messages"]:
            if message.get("channel", channel) != channel:
                raise InvalidJob
            yield message
        metadata = page.get("response_metadata", {})
        cursor = metadata.get("next_cursor", "")
        if metadata.get("warnings") or not isinstance(cursor, str):
            raise InvalidJob
        if not cursor and page.get("has_more") is False:
            return
        if not cursor.strip() or cursor in seen:
            raise InvalidJob
        seen.add(cursor)
        params["cursor"] = cursor


async def stale(slack, channel, at):
    # Slack timestamps are fixed-width microseconds. Do not round the cutoff.
    if re.search(r"\.\d{7}", at):
        raise InvalidJob
    cutoff = timestamp(slack_time(at))
    # A reply can belong to any retained root, even one older than the cutoff.
    async for parent in messages(slack, channel):
        root = timestamp(parent["ts"])
        if root > cutoff:
            return True
        count = parent.get("reply_count", 0)
        if type(count) is not int or count < 0:
            raise InvalidJob
        if "latest_reply" in parent and timestamp(parent["latest_reply"]) > cutoff:
            return True
        if not count:
            if (parent.get("replies") or "latest_reply" in parent
                    or parent.get("thread_ts") == root and "reply_count" not in parent):
                raise InvalidJob
            continue
        replies = set()
        found_root = False
        async for item in messages(slack, channel, root=root):
            ts = timestamp(item["ts"])
            if ts > cutoff:
                return True
            if ts == root:
                if found_root:
                    raise InvalidJob
                found_root = True
            else:
                if item["thread_ts"] != root or ts in replies or ts < root:
                    raise InvalidJob
                replies.add(ts)
        if (not found_root or len(replies) != count
                or ("latest_reply" in parent and max(replies) != parent["latest_reply"])):
            raise InvalidJob
    # Recheck the head after pagination before crossing the write boundary.
    async for item in messages(slack, channel, oldest=cutoff, inclusive=False):
        if timestamp(item["ts"]) > cutoff:
            return True
    return False


# All explicit sends run on the host event loop. Reject overlap instead of
# queuing a send behind an earlier request with an aging authorization.
_sending = set()


async def send_checked(slack, team, user, job, *, service=None):
    key = team, job["channel"]
    if key in _sending:
        return NO_HISTORY
    _sending.add(key)
    try:
        return await _send(slack, team, user, job, service)
    finally:
        _sending.remove(key)


async def _send(slack, team, user, job, service):
    channel = job["channel"]
    if not re.fullmatch(r"[CDG][A-Z0-9]{1,63}", channel):
        return FORBIDDEN
    identity = await send_lookup(slack, "auth.test")
    if (identity["team_id"] != team or identity["user_id"] != user
            or bool(identity.get("bot_id")) != (service is not None)):
        return FORBIDDEN
    chat = (await send_lookup(slack, "conversations.info", channel=channel))["channel"]
    if (chat["id"] != channel or chat.get("is_archived") or chat.get("is_ext_shared")
            or chat.get("is_org_shared") or chat.get("context_team_id", team) != team
            or channel.startswith("D") != (chat.get("is_im") is True)):
        return FORBIDDEN
    if service is not None:
        if channel.startswith("D"):
            if chat["user"] not in service["allowed_senders"] or chat["user"] == user:
                return FORBIDDEN
        elif channel not in service["group_channels"]:
            return FORBIDDEN
    if chat.get("is_member") is not True or channel.startswith("D"):
        if (chat.get("is_member", True) is not True
                or not (chat.get("is_im") or chat.get("is_mpim"))):
            return FORBIDDEN
        roster = await send_lookup(slack, "conversations.members", channel=channel)
        members = roster["members"]
        if (not isinstance(members, list) or user not in members or roster.get("has_more")
                or roster.get("response_metadata", {}).get("next_cursor")):
            return FORBIDDEN
        if channel.startswith("D") and set(members) != {user, chat["user"]}:
            return FORBIDDEN

    try:
        async with asyncio.timeout(20):
            if await stale(slack, channel, job["at"]):
                return 409, {"error": "stale"}
    except Exception:
        return NO_HISTORY

    try:
        response = await post_plain(slack, channel, job["text"])
        if response.status_code in (401, 403):
            return FORBIDDEN
        if response.status_code == 429:
            return UNAVAILABLE
        receipt = response.raise_for_status().json()
        if receipt.get("ok") is False and receipt.get("error") in {
                "missing_scope", "not_in_channel", "channel_not_found", "invalid_auth",
                "token_revoked", "token_expired", "account_inactive", "is_archived",
                "no_permission", "restricted_action", "posting_to_general_channel_denied"}:
            return FORBIDDEN
        message = receipt["message"]
        if (receipt["ok"] is not True or receipt["channel"] != channel
                or message["user"] != user or message.get("bot_id") != identity.get("bot_id")
                or message["ts"] != receipt["ts"]):
            return UNCERTAIN
        return 200, {"message_id": channel + ":" + timestamp(receipt["ts"])}
    except Exception:
        return UNCERTAIN
