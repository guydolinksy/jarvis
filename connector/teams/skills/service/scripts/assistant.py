"""One explicit, BE-authorized Teams send to an existing chat."""
import asyncio
import re
from datetime import UTC, datetime, timedelta

from backend import settings
from skills.directory.scripts.directory import chats, identity, mail, resolve, still_current
from web import CHAT, MESSAGE


async def destination(worker, session, payload):
    api, web, account = session
    channel = payload["channel"]
    config = await settings(api)
    if (not worker.registered() or worker.active is not session or not config
            or worker.config_id != payload["config_id"] or identity(config) != account
            or web.region != account[2] or not CHAT.fullmatch(channel)):
        raise ValueError

    people = {row["uid"]: mail(row["email"]) for row in config["directory"]}
    if len(people) != len(config["directory"]) or len(set(people.values())) != len(people):
        raise ValueError
    address = people[payload["user_id"]]
    service = account[0]
    bindings = await resolve(web, [service, address])
    native = bindings[address]
    if (bindings[service] != web.owner or native == web.owner
            or native not in config["allowed_senders"]):
        raise ValueError
    kind, members, _ = (await chats(web, checking=channel))[channel]
    if native not in members or (kind == "group" and channel not in config["group_channels"]):
        raise ValueError
    if not await still_current(worker, session, config):
        raise ValueError


def arrival(item, channel):
    if (not MESSAGE.fullmatch(str(item["id"])) or item.get("conversationid", channel) != channel
            or item.get("replies") or item.get("replyCount") or item.get("hasMoreReplies")):
        raise ValueError
    value = item["originalarrivaltime"]
    # Teams chat timestamps need at least millisecond precision. Do not let
    # fromisoformat silently discard significant sub-microsecond digits.
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                        r"\.[0-9]{3,6}0*(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
        raise ValueError
    return datetime.fromisoformat(value)


async def fresh(web, channel, at):
    # Overlap the boundary for an exclusive millisecond startTime.
    floor = (at - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1) - 1
    if floor < 0:
        raise ValueError
    # After paging, read the head again so the last read covers new arrivals.
    head = None
    for recheck in (False, True):
        async for status, body in web.history_pages(channel, floor):
            meta, rows = body["_metadata"], body["messages"]
            if (status != 200 or not isinstance(meta, dict) or not isinstance(rows, list)
                    or any(part.get(flag) for part in (body, meta)
                           for flag in ("isPartialResponse", "isPartialData", "isTruncated",
                                        "nextLink", "@odata.nextLink", "hasMoreReplies"))
                    or ((head is None or recheck) and meta.get("forwardLink"))):
                raise ValueError
            if any(arrival(row, channel) > at for row in rows):
                return False
            link = meta.get("backwardLink")
            if recheck:
                if (rows, link) != head:
                    raise ValueError
                return True
            if link is None:
                if len(rows) >= 200 or any(part.get(flag) for part in (body, meta)
                                           for flag in ("hasMore", "hasMoreMessages")):
                    raise ValueError
                if head is None:
                    return True
                break
            if not isinstance(link, str) or not link.strip() or not rows:
                raise ValueError
            if head is None:
                head = rows, link
        else:
            raise ValueError


async def send_assistant(worker, session, payload):
    if payload["as"] != "assistant":
        return 501, {"error": "unsupported"}
    _, web, _ = session
    channel = payload["channel"]
    writing = False
    try:
        async with asyncio.timeout(25), worker.send_lock:
            at = datetime.fromisoformat(payload["at"])
            await destination(worker, session, payload)
            if not await fresh(web, channel, at):
                return 409, {"error": "stale"}
            if not worker.registered() or worker.active is not session:
                raise ValueError
            writing = True
            receipt = await web.send(channel, payload["text"])
            return 200, {"message_id": receipt}
    except Exception:
        if writing:
            return 502, {"error": "uncertain"}
        return 424, {"error": "freshness_unavailable"}
