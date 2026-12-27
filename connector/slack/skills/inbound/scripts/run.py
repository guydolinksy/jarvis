import json
import os
import re
import time
from datetime import datetime, timezone
from functools import cache

import httpx

from access import membership
from adapter.web import InvalidJob, pages, send_notice, slack_time, timestamp


@cache
def opt_in_channels():
    channels = json.loads(os.getenv("REQUIRE_OPT_IN_CHANNELS", "[]"))
    if not isinstance(channels, list) or not all(
            isinstance(channel, str) and re.fullmatch(r"[CG][A-Z0-9]{1,63}", channel)
            for channel in channels):
        raise SystemExit("REQUIRE_OPT_IN_CHANNELS must be a JSON array of Slack channel IDs")
    return frozenset(channels)


async def discover(be, route):
    if route["channel_type"] == "group":
        route = dict(route, require_opt_in=route["channel_id"] in opt_in_channels())
    response = await be.post("slack/channels", json=route)
    if response.status_code != 200:
        raise InvalidJob
    return response.json()


async def sync_channel(be, slack, cfg, route, binding):
    channel = route["channel_id"]
    group = route["channel_type"] == "group"
    previous = binding["cursor"]
    since = max(slack_time(cfg["receive_since"]), slack_time(binding["since"]))
    if not group and route["sender"] in cfg["sender_since"]:
        since = max(since, slack_time(cfg["sender_since"][route["sender"]]))
    oldest = max(since, timestamp(previous)) if previous is not None else since
    latest = f"{time.time() - 2:.6f}"
    if latest <= oldest:
        return
    window = dict(channel=channel, oldest=oldest, latest=latest, inclusive=True)
    pending = {}

    def collect(msg):
        ts = timestamp(msg["ts"])
        if ts > latest or ts < since or (previous and ts <= previous):
            return
        sender = msg.get("user")
        if (msg.get("type") == "message" and sender != cfg["user_id"]
                and sender in route["members"] and sender in cfg["_eligible"]
                and not msg.get("bot_id") and not msg.get("app_id")
                and msg.get("subtype") in (None, "file_share", "me_message", "thread_broadcast")
                and msg.get("team", cfg["team_id"]) == cfg["team_id"]
                and msg.get("text", "").strip()):
            thread = msg.get("thread_ts")
            pending[ts] = (sender, msg["text"], timestamp(thread) if thread else None)

    # Older roots can have new replies. Only collect text inside the authorized window.
    history = dict(channel=channel, latest=latest, inclusive=True)
    async for root in pages(slack, "conversations.history", "messages", **history):
        collect(root)
        if (root.get("reply_count") and root.get("thread_ts", root["ts"]) == root["ts"]
                and timestamp(root.get("latest_reply", oldest)) >= oldest):
            async for msg in pages(slack, "conversations.replies", "messages",
                                   ts=root["ts"], **window):
                collect(msg)

    for ts, (sender, text, thread) in sorted(pending.items()):
        if group:
            current = await membership(slack, channel, cfg["user_id"])
            if current != route["members"]:
                await discover(be, dict(route, members=current))
                return
        payload = dict(route, sender=sender, message_id=f"{channel}:{ts}", text=text, thread=thread)
        payload["occurred_at"] = datetime.fromtimestamp(int(ts[:10]), timezone.utc).replace(
            microsecond=int(ts[11:])).isoformat()
        response = await be.post("slack/inbound", json=payload)
        if response.status_code != 200:
            raise InvalidJob
        result = response.json()
        if result["status"] not in ("accepted", "duplicate"):
            raise InvalidJob
        error = result.get("walk_in_error")
        if (route["channel_type"] == "D" and result["status"] == "accepted"
                and sender == route["sender"] and isinstance(error, str)
                and error.strip() and len(error) <= 4000):
            # The accepted event owns the only send attempt, even if the cursor write fails.
            try:
                await send_notice(slack, channel, error)
            except (httpx.HTTPError, ValueError, AttributeError, InvalidJob):
                print("Slack walk-in reply unconfirmed", flush=True)
        offset = dict(revision=route["revision"], channel_id=channel, previous=previous, cursor=ts)
        if group:
            offset.update(channel_type="group", instance=cfg["instance"])
        response = await be.post("slack/cursor", json=offset)
        if response.status_code != 204:
            raise InvalidJob
        previous = ts


async def direct_messages(be, slack, cfg):
    service = cfg["user_id"]
    async for dm in pages(slack, "conversations.list", "channels", types="im", exclude_archived=True):
        sender, channel = dm.get("user"), dm["id"]
        if (dm.get("is_im") is not True or dm.get("is_mpim") or dm.get("is_ext_shared")
                or sender not in cfg["_eligible"] or sender == service or dm.get("is_archived")
                or not re.fullmatch(r"[UW][A-Z0-9]+", sender)
                or not re.fullmatch(r"D[A-Z0-9]+", channel)):
            continue
        route = dict(revision=cfg["revision"], instance=cfg["instance"], channel_type="D",
                     channel_id=channel, sender=sender, members=[service, sender],
                     verified_email=cfg["_eligible"][sender])
        try:
            await sync_channel(be, slack, cfg, route, await discover(be, route))
        except Exception:
            print("Slack DM synchronization deferred", flush=True)


async def groups(be, slack, cfg, known, read_history):
    service = cfg["user_id"]
    base = dict(revision=cfg["revision"], instance=cfg["instance"], channel_type="group")
    seen = set()
    # users.conversations limits discovery to channels the authenticated account joined.
    async for chat in pages(slack, "users.conversations", "channels",
                            types="public_channel,private_channel,mpim", exclude_archived=True):
        channel = chat["id"]
        if (not re.fullmatch(r"[CG][A-Z0-9]{1,63}", channel) or channel in seen
                or chat.get("is_im") or chat.get("is_ext_shared") or chat.get("is_org_shared")
                or chat.get("is_archived") or chat.get("is_member") is False
                or chat.get("context_team_id", cfg["instance"]) != cfg["instance"]):
            continue
        seen.add(channel)
        route = dict(base, channel_id=channel, name=(chat.get("name") or channel)[:512])
        try:
            route["members"] = await membership(slack, channel, service)
            binding = await discover(be, route)
            if route["members"]:
                known.add(channel)
                if read_history:
                    await sync_channel(be, slack, cfg, route, binding)
            else:
                known.discard(channel)
        except Exception:
            print("Slack group synchronization deferred", flush=True)
    if not read_history:
        # Only revoke absent channels after a complete, successful enumeration.
        for channel in known - seen:
            await discover(be, dict(base, channel_id=channel, name=channel, members=[]))
            known.discard(channel)
