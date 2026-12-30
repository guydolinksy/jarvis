"""Check the selected service destination before one explicit MCP submission."""
import asyncio
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from slixmpp import JID

from configuration import same_config, settings
from skills.directory.scripts.run import lookup
from transport import bare, destination_page, session_matches


def instant(value):
    match = re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.(\d{1,6}))?(?:Z|[+-]\d\d:\d\d)", value)
    if not match:
        raise ValueError()
    return datetime.fromisoformat(value).astimezone(timezone.utc), len(match[1] or "")


def destination_time(message, stamp, sender, channel, room):
    source = JID(message.attrib["from"]).bare
    if room:
        if source != channel or message.get("type") != "groupchat":
            raise ValueError()
    elif (message.get("type", "normal") not in ("normal", "chat")
          or {source, JID(message.attrib["to"]).bare} != {sender, channel}):
        raise ValueError()
    return instant(stamp)


async def stale(xmpp, sender, channel, room, at):
    # An empty range alone cannot distinguish a quiet chat from a disabled archive.
    recent, size, _ = await destination_page(xmpp, sender, channel, room, None, None)
    (anchor, message, stamp), = recent
    if not anchor.strip() or size < 1:
        raise ValueError()
    latest, _ = destination_time(message, stamp, sender, channel, room)
    if latest > at:
        return True
    # Include the whole boundary second, even on servers that truncate timestamps.
    start = at.replace(microsecond=0)
    seen = set()
    cursor = total = None
    ambiguous = False
    while True:
        entries, count, complete = await destination_page(
            xmpp, sender, channel, room, start, cursor)
        for uid, message, stamp in entries:
            when, digits = destination_time(message, stamp, sender, channel, room)
            if when > at:
                return True
            if when < start or not uid.strip() or uid in seen:
                raise ValueError()
            seen.add(uid)
            # A truncated timestamp can straddle the cutoff.
            if when + timedelta(microseconds=10 ** (6 - digits) - 1) > at:
                ambiguous = True
        if (total is not None and count != total) or len(seen) > count:
            raise ValueError()
        total = count
        if complete:
            if len(seen) != count or ambiguous or (latest >= start and anchor not in seen):
                raise ValueError()
            return False
        if not entries or len(seen) >= count:
            raise ValueError()
        cursor = entries[-1][0]


async def send(workers, payload):
    try:
        channel = payload["channel"]
        text = payload["text"]
        at, _ = instant(payload["at"])
        if (payload["as"] != "assistant" or bare(channel) != channel
                or at > datetime.now(timezone.utc)
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text)):
            return 422, {"error": "invalid"}
        worker = workers.get(payload["config_id"])
        if not worker:
            return 403, {"error": "forbidden"}
        async with asyncio.timeout(15), worker.send_lock:
            current = worker.active
            if current is None:
                raise ConnectionError()
            api, config, xmpp, stopped = current
            sender = bare(config["jid"])
            domain = JID(channel).domain
            room = None
            members = None
            if domain in config["muc_domains"]:
                room = worker.rooms.rooms.get(channel) if worker.rooms else None
                if (not room or not room.joined.is_set() or room.lost
                        or config["xmpp_transport"] == "plaintext"):
                    raise ValueError()
                members = await room.members()
                if members != room.registered:
                    raise ValueError()
            else:
                if (channel == sender or domain != JID(sender).domain
                        or channel not in config["allowed_senders"]):
                    return 403, {"error": "forbidden"}
                _, email = config["verified"][channel]
                if await lookup(xmpp, config, email) != channel:
                    raise ValueError()

            def valid():
                return (worker.current() and current is worker.active and not stopped.is_set()
                        and session_matches(xmpp, sender, config["xmpp_transport"])
                        and (room is None or (worker.rooms.rooms.get(channel) is room
                             and not room.lost and not room.refresh_queued
                             and room.registered == members)))

            latest = await settings(api)
            if (not same_config(config, latest) or not valid()
                    or (room and channel not in latest["group_channels"])):
                raise ValueError()
            message = xmpp.make_message(mto=channel, mbody=text,
                                        mtype="groupchat" if room else "chat")
            token = uuid4().hex
            message["id"] = token
            if await stale(xmpp, sender, channel, room, at):
                return 409, {"error": "stale"}
            if not valid():
                raise ValueError()
            try:
                message.send()
            except Exception:
                return 502, {"error": "uncertain"}
            return 200, {"message_id": token}
    except Exception:
        return 424, {"error": "freshness_unavailable"}
