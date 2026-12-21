"""Poll dedicated Slack conversations independently of leased personal history jobs."""
import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import re
import ssl
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

import httpx

logging.disable(logging.CRITICAL)


class InvalidJob(Exception):
    """A configuration, authorization or permanent request error."""


class LostLease(Exception):
    """The worker must stop without finalizing."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


async def post(be, path, body):
    response = await be.post(path, json=body)
    if response.status_code == 409:
        raise LostLease
    if response.status_code == 204:
        return None
    if path == "claim" and response.status_code == 200:
        return response.json()
    if response.status_code in (400, 401, 403, 404, 422):
        raise InvalidJob
    raise RuntimeError("Worker API unavailable")


async def slack_get(client, method, *, replay=True, **params):
    while True:
        result = await client.get(method, params=params)
        if result.status_code == 429:
            await asyncio.sleep(max(1, int(result.headers.get("Retry-After", "60"))))
            continue
        result.raise_for_status()
        data = result.json()
        if data.get("ok"):
            return data
        if data.get("error") in {"internal_error", "fatal_error", "service_unavailable",
                                "request_timeout", "ratelimited"}:
            raise RuntimeError("Slack unavailable")
        if replay and data.get("error") == "invalid_cursor" and params.get("cursor"):
            # Slack cursors expire. Replay this channel or thread from its beginning.
            del params["cursor"]
            continue
        raise InvalidJob


def record(team, channel, event):
    msg = event.get("message") if event.get("subtype") == "message_changed" else event
    deleted = event.get("subtype") in {"message_deleted", "tombstone"}
    ts = event.get("deleted_ts") or msg["ts"]
    provenance = {"platform": "slack", "team_id": team, "channel_id": channel, "ts": ts}
    for key in ("user", "bot_id", "thread_ts"):
        if msg.get(key):
            provenance[key] = msg[key]
    item = {"record_id": f"{team}:{channel}:{ts}", "provenance": provenance}
    if deleted:
        return dict(item, operation="delete")
    if msg.get("text"):
        return dict(item, operation="upsert", content=msg["text"])
    return None


async def mine(job, update):
    cfg = job["config"]
    team, user, channels = cfg["team_id"], cfg["user_id"], cfg["channel_ids"]
    token = job["credentials"]["token"]
    if not (re.fullmatch(r"T[A-Z0-9]+", team) and re.fullmatch(r"[UW][A-Z0-9]+", user)
            and isinstance(channels, list) and channels and len(set(channels)) == len(channels)
            and all(re.fullmatch(r"[CDG][A-Z0-9]+", c) for c in channels)
            and token.startswith("xoxp-") and token.isascii() and token.isprintable()):
        raise InvalidJob
    scope = digest([job["job_id"], job["user_id"], team, user, channels])
    state = job["checkpoint"]
    if state.get("scope") != scope:
        state = {"scope": scope, "index": 0}
    async with httpx.AsyncClient(base_url="https://slack.com/api/", timeout=30,
                                 headers={"Authorization": "Bearer " + token},
                                 trust_env=False) as slack:
        identity = await slack_get(slack, "auth.test")
        if identity.get("team_id") != team or identity.get("user_id") != user or identity.get("bot_id"):
            raise InvalidJob
        while state["index"] < len(channels):
            channel = channels[state["index"]]
            roots = state.get("threads", [])
            params = {"channel": channel, "limit": 15}
            if roots:
                params["ts"] = roots[0]
            cursor = state.get("reply_cursor" if roots else "cursor")
            if cursor:
                params["cursor"] = cursor
            data = await slack_get(slack, "conversations.replies" if roots
                                   else "conversations.history", **params)
            messages = data["messages"]
            following = (data.get("response_metadata") or {}).get("next_cursor", "")
            if data.get("has_more") and not following:
                raise RuntimeError("Incomplete Slack pagination")
            next_state = dict(state)
            if roots:
                next_state["reply_cursor"] = following
                if not following:
                    next_state["threads"] = roots[1:]
            else:
                next_state["cursor"] = following
                next_state["threads"] = [m["ts"] for m in messages if m.get("reply_count")
                                         and m.get("thread_ts", m["ts"]) == m["ts"]]
            if not next_state["threads"] and not next_state.get("cursor"):
                next_state = {"scope": scope, "index": state["index"] + 1}
            records = {}
            for msg in messages:
                if roots and msg["ts"] == roots[0]:
                    continue
                item = record(team, channel, msg)
                if item:
                    records[item["record_id"]] = item
            page = {"records": list(records.values()), "checkpoint": next_state}
            await update("page", page_id=digest([state, page]), **page)
            state = next_state


async def run_job(be, job):
    prefix = quote(job["job_id"], safe="") + "/"

    async def update(action, **body):
        await post(be, prefix + action, dict(body, lease=job["lease"]))

    async def heartbeat():
        while True:
            await asyncio.sleep(60)
            await update("heartbeat")

    work = asyncio.create_task(mine(job, update))
    renew = asyncio.create_task(heartbeat())
    try:
        await asyncio.wait([work, renew], return_when=asyncio.FIRST_COMPLETED)
        if renew.done():
            await renew
        success = retryable = False
        try:
            await work
            success = True
        except LostLease:
            return
        except (InvalidJob, KeyError, TypeError, AttributeError):
            pass
        except Exception:
            retryable = True
        await update("finish", success=success, retryable=retryable)
    finally:
        for task in (work, renew):
            task.cancel()
        await asyncio.gather(work, renew, return_exceptions=True)


def slack_time(iso):
    date = datetime.fromisoformat(iso)
    if date.utcoffset() is None:
        raise InvalidJob
    return f"{int(date.timestamp())}.{date.microsecond:06d}"


def timestamp(value):
    if not re.fullmatch(r"[0-9]{10}\.[0-9]{6}", value):
        raise InvalidJob
    return value


async def pages(slack, method, key, **params):
    cursor = ""
    seen = set()
    while True:
        data = await slack_get(slack, method, replay=False, limit=100, cursor=cursor, **params)
        for item in data[key]:
            yield item
        cursor = (data.get("response_metadata") or {}).get("next_cursor", "")
        if not cursor and not data.get("has_more"):
            return
        if not cursor or cursor in seen:
            raise InvalidJob
        seen.add(cursor)


def mailbox(value):
    if not isinstance(value, str) or len(value) > 254 or not value.isascii():
        return None
    if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", value) or not value.isprintable():
        return None
    return value.lower()


async def directory(slack, cfg):
    """Build a one-pass workspace snapshot, excluding ambiguous mailboxes in both directions."""
    seen = set()
    owners = {}
    verified = {}
    async for user in pages(slack, "users.list", "members", team_id=cfg["team_id"]):
        member = user["id"]
        if member in seen:
            raise InvalidJob
        seen.add(member)
        email = mailbox((user.get("profile") or {}).get("email"))
        if not email or user.get("deleted") is True:
            continue
        owners[email] = member if email not in owners else None
        if (user.get("team_id") == cfg["team_id"] and member != cfg["user_id"]
                and re.fullmatch(r"[UW][A-Z0-9]{1,63}", member)
                and user.get("deleted") is False and user.get("is_bot") is False
                and not user.get("is_app_user") and not user.get("is_stranger")
                and not user.get("is_invited_user") and user.get("is_email_confirmed") is True):
            verified[member] = email
    return {member: email for member, email in verified.items() if owners[email] == member}


class Directory:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.scope = None
        self.expires = 0
        self.members = {}

    async def resolve(self, be, slack, cfg):
        async with self.lock:
            scope = (cfg["instance"], cfg["user_id"], cfg["revision"], digest(cfg["directory"]))
            if self.scope == scope and time.monotonic() < self.expires:
                return cfg, self.members
            members = await directory(slack, cfg)
            by_email = {email: member for member, email in members.items()}
            identities = []
            seen = set()
            matched = set()
            for person in cfg["directory"]:
                member = by_email.get(mailbox(person["email"]))
                uid = person["uid"]
                if member:
                    if member in matched or uid in seen:
                        raise InvalidJob
                    matched.add(member)
                    seen.add(uid)
                    identities.append(dict(uid=uid, member_id=member))
            response = await be.post("slack/identities", json=dict(
                revision=cfg["revision"], instance=cfg["instance"], account=cfg["user_id"],
                identities=identities))
            response.raise_for_status()
            updated = response.json()
            if (updated["instance"] != cfg["instance"] or updated["team_id"] != cfg["team_id"]
                    or updated["user_id"] != cfg["user_id"] or updated["token"] != cfg["token"]
                    or updated["enabled"] is not True or updated["directory"] != cfg["directory"]):
                raise InvalidJob
            self.scope = (*scope[:2], updated["revision"], scope[3])
            self.members = members
            self.expires = time.monotonic() + 60
            return updated, members


async def membership(slack, channel, service):
    started = time.monotonic()
    members = set()
    async for member in pages(slack, "conversations.members", "members", channel=channel):
        if not re.fullmatch(r"[UW][A-Z0-9]{1,63}", member) or member in members:
            raise InvalidJob
        members.add(member)
        if len(members) > 10000:
            raise InvalidJob
    if time.monotonic() - started >= 240:
        raise InvalidJob
    return sorted(members) if service in members else []


async def discover(be, route):
    response = await be.post("slack/channels", json=route)
    if response.status_code != 200:
        raise InvalidJob
    return response.json()


async def sync_channel(be, slack, cfg, route, binding):
    channel = route["channel_id"]
    group = route["channel_type"] == "group"
    previous = binding["cursor"]
    since = max(slack_time(cfg["receive_since"]), slack_time(binding["since"]))
    if not group:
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
                and sender in route["members"] and sender in cfg["_verified"]
                and not msg.get("bot_id") and not msg.get("app_id")
                and msg.get("subtype") in (None, "file_share", "me_message", "thread_broadcast")
                and msg.get("team", cfg["team_id"]) == cfg["team_id"]
                and msg.get("text", "").strip()):
            pending[ts] = (sender, msg["text"])

    # Older roots can have new replies. Only collect text inside the authorized window.
    history = dict(channel=channel, latest=latest, inclusive=True)
    async for root in pages(slack, "conversations.history", "messages", **history):
        collect(root)
        if (root.get("reply_count") and root.get("thread_ts", root["ts"]) == root["ts"]
                and timestamp(root.get("latest_reply", oldest)) >= oldest):
            async for msg in pages(slack, "conversations.replies", "messages",
                                   ts=root["ts"], **window):
                collect(msg)

    for ts, (sender, text) in sorted(pending.items()):
        if group:
            current = await membership(slack, channel, cfg["user_id"])
            if current != route["members"]:
                await discover(be, dict(route, members=current))
                return
        payload = dict(route, sender=sender, message_id=f"{channel}:{ts}", text=text)
        if group:
            payload["occurred_at"] = datetime.fromtimestamp(int(ts[:10]), timezone.utc).replace(
                microsecond=int(ts[11:])).isoformat()
        response = await be.post("slack/inbound", json=payload)
        if response.status_code != 200 or response.json()["status"] not in ("accepted", "duplicate"):
            raise InvalidJob
        offset = dict(revision=route["revision"], channel_id=channel, previous=previous, cursor=ts)
        if group:
            offset.update(channel_type="group", instance=cfg["instance"])
        response = await be.post("slack/cursor", json=offset)
        if response.status_code != 204:
            raise InvalidJob
        previous = ts


async def direct_messages(be, slack, cfg):
    allowed = set(cfg["allowed_senders"]).intersection(cfg["_verified"])
    service = cfg["user_id"]
    async for dm in pages(slack, "conversations.list", "channels", types="im", exclude_archived=True):
        sender, channel = dm.get("user"), dm["id"]
        if (dm.get("is_im") is not True or dm.get("is_mpim") or dm.get("is_ext_shared")
                or sender not in allowed or sender == service
                or not re.fullmatch(r"[UW][A-Z0-9]+", sender)
                or not re.fullmatch(r"D[A-Z0-9]+", channel)):
            continue
        route = dict(revision=cfg["revision"], instance=cfg["instance"], channel_type="D",
                     channel_id=channel, sender=sender, members=[service, sender])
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


async def onboarding(be, slack, cfg):
    revision = cfg["revision"]
    response = await be.get("slack/outbound", params={"revision": revision})
    if response.status_code == 204:
        return
    if response.status_code != 200:
        raise InvalidJob
    job = response.json()
    if job.get("email") is not None:
        email = mailbox(job["email"])
        recipient = next((member for member, address in cfg["_verified"].items()
                          if address == email), None)
        if (not recipient or job.get("recipient") not in (None, recipient)
                or sum(mailbox(person["email"]) == email for person in cfg["directory"]) != 1):
            raise InvalidJob
    else:
        recipient = job["recipient"]
        if recipient not in cfg["_verified"]:
            raise InvalidJob
    if (not re.fullmatch(r"[UW][A-Z0-9]{1,63}", recipient) or recipient == cfg["user_id"]
            or not job["text"].strip() or not re.fullmatch(r"[A-Za-z0-9_-]+", job["id"])):
        raise InvalidJob
    opened = await slack.post("conversations.open", json={"users": recipient, "return_im": True})
    opened.raise_for_status()
    result = opened.json()
    dm = result["channel"]
    if (not result.get("ok") or dm.get("is_im") is not True or dm.get("user") != recipient
            or dm.get("is_ext_shared") or not re.fullmatch(r"D[A-Z0-9]+", dm["id"])):
        raise InvalidJob
    mapped = await be.post(f"slack/outbound/{job['id']}",
                           json=dict(revision=revision, channel_id=dm["id"], recipient=recipient))
    if mapped.status_code != 204:
        raise InvalidJob
    # One attempt only. An ambiguous transport failure must never replay the send.
    sent = await slack.post("chat.postMessage", json=dict(channel=dm["id"], text=job["text"],
                            mrkdwn=False, unfurl_links=False, unfurl_media=False))
    sent.raise_for_status()
    if not sent.json().get("ok"):
        raise InvalidJob


async def service_sync(be, mode, cache, resolver):
    response = await be.get("slack")
    if response.status_code == 403:
        return
    response.raise_for_status()
    cfg = response.json()
    if cfg["enabled"] is not True or (mode not in ("outbound", "identities") and cfg["receive_enabled"] is not True):
        return
    team, service, token = cfg["team_id"], cfg["user_id"], cfg["token"]
    if not (team == cfg["instance"] and re.fullmatch(r"T[A-Z0-9]+", team)
            and re.fullmatch(r"[UW][A-Z0-9]+", service) and re.fullmatch(r"xox[bp]-[!-~]+", token)):
        raise InvalidJob
    async with httpx.AsyncClient(base_url="https://slack.com/api/", timeout=30,
                                 headers={"Authorization": "Bearer " + token},
                                 verify=ssl.create_default_context(), trust_env=False) as slack:
        identity = await slack_get(slack, "auth.test")
        if identity["team_id"] != team or identity["user_id"] != service:
            raise InvalidJob
        cfg, verified = await resolver.resolve(be, slack, cfg)
        cfg["_verified"] = verified
        if mode == "identities" or (mode != "outbound" and cfg["receive_enabled"] is not True):
            return
        if mode == "outbound":
            await onboarding(be, slack, cfg)
        elif mode == "direct":
            await direct_messages(be, slack, cfg)
        else:
            known = cache.setdefault((team, service), set())
            known.update(cfg["group_channels"])
            await groups(be, slack, cfg, known, mode == "history")


async def service_loop(be, mode, resolver):
    cache = {}
    while True:
        try:
            await service_sync(be, mode, cache, resolver)
        except Exception:
            print(f"Slack {mode} synchronization deferred", flush=True)
        await asyncio.sleep({"membership": 90, "identities": 60}.get(mode, 30))


def backend_origin():
    value = os.environ["JARVIS_URL"].removesuffix("/")
    if not re.fullmatch(
            r"(?i:https?)://(?:\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::[0-9]{1,5})?", value):
        raise ValueError("Invalid backend origin")
    parsed = urlsplit(value)
    host = parsed.hostname
    if not host or parsed.port == 0:
        raise ValueError("Invalid host or port")
    if ":" in host:
        ipaddress.IPv6Address(host)
    elif re.fullmatch(r"[0-9.]+", host):
        ipaddress.IPv4Address(host)
    elif len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                               for label in host.rstrip(".").split(".")) or host.endswith(".."):
        raise ValueError("Invalid hostname")
    return parsed.scheme + "://" + parsed.netloc


async def main():
    origin = backend_origin()
    token = os.environ["JARVIS_WORKER_TOKEN"]
    if not token.strip():
        raise SystemExit("Invalid worker configuration")
    async with httpx.AsyncClient(base_url=origin + "/api/v1/workers/slack/", timeout=30,
                                 headers={"Authorization": "Bearer " + token},
                                 follow_redirects=False, verify=ssl.create_default_context(),
                                 trust_env=False) as be:
        async with httpx.AsyncClient(base_url=origin + "/api/v1/internal/", timeout=30,
                                     headers=be.headers, follow_redirects=False,
                                     verify=ssl.create_default_context(),
                                     trust_env=False) as routing:
            resolver = Directory()
            modes = ("identities", "direct", "membership", "history", "outbound")
            await asyncio.gather(mining_loop(be), *(service_loop(routing, mode, resolver) for mode in modes))


async def mining_loop(be):
    while True:
        try:
            job = await post(be, "claim", {})
            if job is None:
                await asyncio.sleep(5)
            else:
                await run_job(be, job)
        except LostLease:
            continue
        except Exception:
            print("Slack worker request deferred", flush=True)
            await asyncio.sleep(15)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        raise SystemExit("Slack worker startup failed") from None
