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
from collections import Counter
from datetime import datetime, timezone
from functools import cache
from urllib.parse import quote, urlsplit

import httpx
from jarvis_common.codec import normalize_email
from jarvis_common.connector_credentials import open_credential
from pymongo import AsyncMongoClient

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


@cache
def tls_context():
    context = ssl.create_default_context()
    ca_file = os.getenv("JARVIS_CA_FILE")
    if ca_file is not None:
        context.load_verify_locations(cafile=ca_file)
    return context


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
        if (method == "conversations.members" and data.get("ok") is False
                and data.get("error") == "channel_not_found" and params["channel"].startswith("D")):
            raise ChatNotFound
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
                                 verify=tls_context(), trust_env=False) as slack:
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
    value = normalize_email(value)
    if len(value) > 254:
        return None
    if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", value) or not value.isprintable():
        return None
    return value


async def directory(slack, cfg):
    """Build a one-pass workspace snapshot, excluding ambiguous mailboxes in both directions."""
    seen = set()
    owners = {}
    eligible = {}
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
                and not user.get("is_invited_user")):
            eligible[member] = email
    return {member: email for member, email in eligible.items() if owners[email] == member}


class Directory:
    def __init__(self, credentials, bearer):
        self.credentials = credentials
        self.bearer = bearer
        self.lock = asyncio.Lock()
        self.scope = None
        self.expires = 0
        self.members = {}
        self.matched = {}

    async def service_token(self, cfg):
        credential_id = cfg["credential_id"]
        if not isinstance(credential_id, str) or not credential_id.strip() or "token" in cfg:
            raise InvalidJob
        document = await self.credentials.find_one({"_id": credential_id})
        if document is None:
            raise InvalidJob
        return open_credential("slack", credential_id, self.bearer, document)

    async def resolve(self, be, slack, cfg, token):
        async with self.lock:
            scope = (cfg["instance"], cfg["user_id"], cfg["revision"], digest(cfg["directory"]))
            if self.scope == scope and time.monotonic() < self.expires:
                return cfg, self.members, self.matched
            members = await directory(slack, cfg)
            by_email = {email: member for member, email in members.items()}
            identities = []
            people = [(person["uid"], mailbox(person["email"])) for person in cfg["directory"]]
            addresses = Counter(email for _, email in people)
            uids = Counter(uid for uid, _ in people)
            for uid, email in people:
                member = by_email.get(email)
                if member and addresses[email] == 1 and uids[uid] == 1:
                    identities.append(dict(uid=uid, member_id=member))
            response = await be.post("slack/identities", json=dict(
                revision=cfg["revision"], instance=cfg["instance"], account=cfg["user_id"],
                identities=identities))
            response.raise_for_status()
            updated = response.json()
            refreshed_token = await self.service_token(updated)
            if (updated["instance"] != cfg["instance"] or updated["team_id"] != cfg["team_id"]
                    or updated["user_id"] != cfg["user_id"] or refreshed_token != token
                    or updated["directory"] != cfg["directory"]):
                raise InvalidJob
            self.scope = (*scope[:2], updated["revision"], scope[3])
            self.members = members
            self.expires = time.monotonic() + 60
            self.matched = {item["member_id"]: members[item["member_id"]] for item in identities}
            return updated, members, self.matched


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
                sent = await slack.post("chat.postMessage", json=dict(
                    channel=channel, text=error, mrkdwn=False, parse="none",
                    unfurl_links=False, unfurl_media=False))
                sent.raise_for_status()
                receipt = sent.json()
                if receipt.get("ok") is not True or receipt.get("channel") != channel:
                    raise InvalidJob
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


def invitation_text(job):
    text, skills = job["text"], job["skills"]
    if not isinstance(text, str) or not isinstance(skills, list):
        raise InvalidJob
    lines = [text] if text.strip() else []
    for skill in skills:
        if not isinstance(skill, dict):
            raise InvalidJob
        name, message = skill["name"], skill["message"]
        if not all(isinstance(part, str) and part.strip() for part in (name, message)):
            raise InvalidJob
        name, message = (" ".join(part.strip().splitlines()) for part in (name, message))
        lines.append(f"{name} - {message}")
    if not lines:
        raise InvalidJob
    return "\n".join(lines)


async def onboarding(be, slack, cfg):
    revision = cfg["revision"]
    response = await be.get("slack/outbound", params={"revision": revision})
    if response.status_code == 204:
        return
    if response.status_code != 200:
        raise InvalidJob
    job = response.json()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job["id"]):
        raise InvalidJob
    try:
        text = invitation_text(job)
        channel = await prepare_invitation(be, slack, cfg, job)
    except httpx.TimeoutException:
        raise
    except (InvalidJob, KeyError, TypeError, ValueError, AttributeError, httpx.HTTPError):
        # No message submission was attempted.
        if "email" in job:
            await report_invitation(be, job["id"], revision, "failure")
        raise

    # Never replay a submission or infer its outcome from a transport error.
    sent = await slack.post("chat.postMessage", json=dict(channel=channel, text=text,
                            mrkdwn=False, parse="none", unfurl_links=False, unfurl_media=False))
    if 400 <= sent.status_code < 500 and sent.status_code != 408:
        accepted = False
    else:
        sent.raise_for_status()
        receipt = sent.json()
        accepted = receipt["ok"]
        if accepted is True:
            if receipt.get("channel") != channel:
                raise InvalidJob
            timestamp(receipt["ts"])
        elif (accepted is not False or not isinstance(receipt.get("error"), str)
              or receipt["error"] in ("", "request_timeout", "internal_error", "fatal_error")):
            raise InvalidJob
    if "email" in job:
        await report_invitation(be, job["id"], revision, "success" if accepted else "failure")
    if not accepted:
        raise InvalidJob


async def report_invitation(be, job_id, revision, status):
    response = await be.post(f"slack/outbound/{job_id}/result",
                             json=dict(revision=revision, status=status))
    response.raise_for_status()


def resolve_recipient(cfg, job):
    if "email" in job:
        email = mailbox(job["email"])
        matches = [member for member, address in cfg["_matched"].items() if address == email]
        if len(matches) != 1:
            raise InvalidJob
        recipient = matches[0]
        if job.get("recipient") not in (None, recipient):
            raise InvalidJob
    else:
        recipient = job["recipient"]
        if recipient not in cfg["_matched"]:
            raise InvalidJob
    if not re.fullmatch(r"[UW][A-Z0-9]{1,63}", recipient) or recipient == cfg["user_id"]:
        raise InvalidJob
    return recipient


class Unreachable(InvalidJob):
    """Slack explicitly rejected the destination."""


class ChatNotFound(Unreachable):
    """Slack explicitly reported that the targeted DM is missing."""


def check_destination(result):
    if result.get("ok") is False and result.get("error") in {
            "user_not_found", "users_not_found", "user_disabled", "user_is_blocked",
            "cannot_dm_user", "cannot_dm_bot"}:
        raise Unreachable


async def open_dm(slack, recipient):
    opened = await slack.post("conversations.open", json={"users": recipient, "return_im": True})
    opened.raise_for_status()
    result = opened.json()
    check_destination(result)
    dm = result["channel"]
    if (result.get("ok") is not True or dm.get("is_im") is not True or dm.get("user") != recipient
            or dm.get("is_mpim") or dm.get("is_ext_shared") or not re.fullmatch(r"D[A-Z0-9]+", dm["id"])):
        raise InvalidJob
    return dm["id"]


async def prepare_invitation(be, slack, cfg, job):
    recipient = resolve_recipient(cfg, job)
    channel = await open_dm(slack, recipient)
    mapped = await be.post(f"slack/outbound/{job['id']}",
                           json=dict(revision=cfg["revision"], channel_id=channel, recipient=recipient))
    if mapped.status_code != 204:
        raise InvalidJob
    return channel


async def deliver_reply(slack, cfg, job):
    channel, sender = job["channel_id"], job["sender"]
    if (job["channel_type"] != "D" or not re.fullmatch(r"D[A-Z0-9]+", channel)
            or sender == cfg["user_id"] or sender not in cfg["_eligible"]
            or not isinstance(job["text"], str) or not job["text"].strip()):
        raise InvalidJob
    source, _, ts = job["message_id"].partition(":")
    timestamp(ts)
    if source != channel:
        raise InvalidJob
    body = dict(channel=channel, mrkdwn=False, parse="none", link_names=False,
                unfurl_links=False, unfurl_media=False)
    if job["thread"] is not None:
        root = timestamp(job["thread"])
        if root > ts:
            raise InvalidJob
        body["thread_ts"] = root

    response = await slack.get("conversations.info", params={"channel": channel})
    response.raise_for_status()
    data = response.json()
    if data.get("ok") is False and data.get("error") == "channel_not_found":
        raise ChatNotFound
    if data.get("ok") is not True:
        raise InvalidJob
    chat = data["channel"]
    if (chat["id"] != channel or chat.get("is_archived") or chat.get("is_ext_shared")
            or chat.get("is_org_shared") or chat.get("context_team_id", cfg["team_id"]) != cfg["team_id"]):
        raise InvalidJob
    if chat.get("is_im") is not True or chat.get("is_mpim") or chat.get("user") != sender:
        raise InvalidJob

    await post_reply(slack, body, job["text"])


async def post_reply(slack, body, text):
    # Escape Slack control characters even with mention parsing disabled.
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    body["text"] = text if len(text) <= 40000 else text[:39999] + "…"
    sent = await slack.post("chat.postMessage", json=body)
    sent.raise_for_status()
    receipt = sent.json()
    if receipt.get("ok") is False and receipt.get("error") == "channel_not_found":
        raise ChatNotFound
    check_destination(receipt)
    if receipt.get("ok") is not True or receipt.get("channel") != body["channel"]:
        raise InvalidJob
    timestamp(receipt["ts"])


async def verified_peer(slack, cfg, job):
    if not mailbox(job["email"]):
        raise InvalidJob
    peer = job["recipient"]
    if peer is not None and peer not in cfg["_eligible"]:
        # A directory miss alone cannot distinguish ambiguity from deletion.
        if not re.fullmatch(r"[UW][A-Z0-9]{1,63}", peer) or peer == cfg["user_id"]:
            raise InvalidJob
        response = await slack.get("users.info", params={"user": peer})
        response.raise_for_status()
        result = response.json()
        check_destination(result)
        user = result["user"]
        if (result.get("ok") is True and user["id"] == peer
                and user.get("team_id") == cfg["team_id"] and user.get("deleted") is True):
            raise Unreachable
        raise InvalidJob
    return resolve_recipient(cfg, job)


async def check_existing_dm(slack, cfg, channel, peer, *, pinned):
    if not re.fullmatch(r"D[A-Z0-9]+", channel):
        raise InvalidJob
    response = await slack.get("conversations.info", params={"channel": channel})
    response.raise_for_status()
    data = response.json()
    if pinned and data.get("ok") is False and data.get("error") == "channel_not_found":
        raise ChatNotFound
    chat = data["channel"]
    if (data.get("ok") is not True or chat["id"] != channel or chat.get("user") != peer
            or chat.get("is_im") is not True or chat.get("is_mpim") or chat.get("is_archived")
            or chat.get("is_ext_shared") or chat.get("is_org_shared")
            or chat.get("context_team_id", cfg["team_id"]) != cfg["team_id"]):
        raise InvalidJob
    service = cfg["user_id"]
    try:
        roster = await membership(slack, channel, service)
    except Unreachable:
        if pinned:
            raise
        raise InvalidJob
    if roster != sorted([service, peer]):
        raise InvalidJob


async def verify_dm(slack, cfg, job):
    channel = job["channel_id"]
    if "text" in job or not job["recipient"]:
        raise InvalidJob
    if channel is not None and not re.fullmatch(r"D[A-Z0-9]+", channel):
        raise InvalidJob
    peer = await verified_peer(slack, cfg, job)
    if channel is None:
        # A list miss can mean a closed DM. Never open one to find out.
        matches = [dm["id"] async for dm in pages(
            slack, "conversations.list", "channels", types="im")
            if dm.get("user") == peer]
        if len(matches) != 1 or not re.fullmatch(r"D[A-Z0-9]+", matches[0]):
            raise InvalidJob
        channel = matches[0]

    ts = None
    if job["message_id"] is not None:
        source, _, value = job["message_id"].partition(":")
        if source != channel:
            raise InvalidJob
        ts = timestamp(value)

    await check_existing_dm(slack, cfg, channel, peer, pinned=job["channel_id"] is not None)
    if ts is None:
        return channel

    # Slack accepts a parent or reply timestamp. Never substitute a nearby message.
    result = await slack_get(slack, "conversations.replies", channel=channel, ts=ts,
                             oldest=ts, latest=ts, inclusive=True, limit=2)
    matches = [m for m in result["messages"] if m.get("ts") == ts]
    if len(matches) != 1:
        raise InvalidJob
    msg = matches[0]
    if (msg.get("type") != "message" or msg.get("user") != peer
            or msg.get("team", cfg["team_id"]) != cfg["team_id"]
            or msg.get("channel", channel) != channel or msg.get("bot_id") or msg.get("app_id")
            or msg.get("subtype") not in (None, "file_share", "me_message", "thread_broadcast")):
        raise InvalidJob
    return channel


async def handle_reply(be, slack, cfg, job):
    kind = job.get("kind", "direct")
    status = "unknown"
    report = dict(revision=cfg["revision"])
    try:
        if "kind" not in job:
            await deliver_reply(slack, cfg, job)
        elif kind == "verify":
            channel = await verify_dm(slack, cfg, job)
        elif kind == "private":
            if (not isinstance(job["text"], str) or not job["text"].strip()
                    or any(key in job for key in ("thread", "channel_type", "message_id", "sender"))):
                raise InvalidJob
            if "channel_id" in job and not re.fullmatch(r"D[A-Z0-9]+", job["channel_id"]):
                raise InvalidJob
            recipient = await verified_peer(slack, cfg, job)
            if "channel_id" in job:
                channel = job["channel_id"]
                await check_existing_dm(slack, cfg, channel, recipient, pinned=True)
            else:
                channel = await open_dm(slack, recipient)
            body = dict(channel=channel, mrkdwn=False, parse="none", link_names=False,
                        unfurl_links=False, unfurl_media=False)
            await post_reply(slack, body, job["text"])
        else:
            raise InvalidJob
        status = "success"
    except ChatNotFound:
        status = "unreachable"
        if kind in ("direct", "verify") or (kind == "private" and "channel_id" in job):
            report["reason"] = "chat_not_found"
    except Unreachable:
        status = "unreachable"
    except (InvalidJob, httpx.HTTPError, KeyError, ValueError, AttributeError, TypeError):
        pass
    if status != "success":
        print(f"Slack reply job {status}", flush=True)
    report["status"] = status
    if status == "success" and kind == "verify" and job["channel_id"] is None:
        report["channel_id"] = channel
    result = await be.post(f"slack/replies/{quote(job['id'], safe='')}/result", json=report)
    result.raise_for_status()


async def replies(be, slack, cfg):
    for _ in range(10):
        response = await be.post("slack/replies/claim", json={"revision": cfg["revision"]})
        if response.status_code in (204, 409):
            return  # Next pass reloads the account and revision.
        if response.status_code != 200:
            raise InvalidJob
        # Claim consumes the reply. Never retry a failed or uncertain post.
        try:
            await handle_reply(be, slack, cfg, response.json())
        except Exception:
            print("Slack interactive reply discarded or unconfirmed", flush=True)
        await asyncio.sleep(1)


async def service_sync(be, mode, cache, resolver):
    response = await be.get("slack")
    if response.status_code == 403:
        return
    response.raise_for_status()
    cfg = response.json()
    team, service, token = cfg["team_id"], cfg["user_id"], await resolver.service_token(cfg)
    if not (team == cfg["instance"] and re.fullmatch(r"T[A-Z0-9]+", team)
            and re.fullmatch(r"[UW][A-Z0-9]+", service) and re.fullmatch(r"xox[bp]-[!-~]+", token)):
        raise InvalidJob
    async with httpx.AsyncClient(base_url="https://slack.com/api/", timeout=30,
                                 headers={"Authorization": "Bearer " + token},
                                 verify=tls_context(), trust_env=False) as slack:
        identity = await slack_get(slack, "auth.test")
        if identity["team_id"] != team or identity["user_id"] != service:
            raise InvalidJob
        cfg, eligible, matched = await resolver.resolve(be, slack, cfg, token)
        cfg["_eligible"] = eligible
        cfg["_matched"] = matched
        if mode == "identities":
            return
        if mode == "replies":
            await replies(be, slack, cfg)
        elif mode == "outbound":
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
        await asyncio.sleep({"replies": 10, "membership": 90, "identities": 60}.get(mode, 30))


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


def backend_client(base_url, token, config_id=None):
    headers = {"Authorization": "Bearer " + token}
    if config_id is not None:
        headers["X-Jarvis-Config-Id"] = config_id
    return httpx.AsyncClient(base_url=base_url, timeout=30, headers=headers,
                             follow_redirects=False, verify=tls_context(), trust_env=False)


async def run_account(base_url, token, credentials, config_id):
    resolver = Directory(credentials, token)
    async with backend_client(base_url, token, config_id) as routing:
        async with asyncio.TaskGroup() as tasks:
            for mode in ("identities", "direct", "membership", "history", "outbound", "replies"):
                tasks.create_task(service_loop(routing, mode, resolver))


async def list_configs(index):
    response = await index.get("slack/configs")
    response.raise_for_status()
    rows = response.json()["configs"]
    if not isinstance(rows, list):
        raise InvalidJob
    configs = {}
    for row in rows:
        if not isinstance(row, dict):
            raise InvalidJob
        key, revision = row.get("config_id"), row.get("revision")
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key) or "," in key:
            continue
        # A repeated ID cannot safely select a single account.
        if key in configs or not isinstance(revision, str) or not revision.strip():
            configs[key] = None
        else:
            configs[key] = revision
    return {key: revision for key, revision in configs.items() if revision is not None}


async def supervise_accounts(base_url, token, credentials):
    running = {}
    async with backend_client(base_url, token) as index:
        try:
            while True:
                try:
                    desired = await list_configs(index)
                except (httpx.HTTPError, InvalidJob, ValueError, KeyError, TypeError):
                    # Existing loops reauthorize with BE on every pass.
                    print("Slack configuration refresh deferred", flush=True)
                    await asyncio.sleep(10)
                    continue
                retired = []
                for key, task in list(running.items()):
                    # Each scheduled pass reads current credentials. An edit
                    # must not restart polling or interrupt a send in progress.
                    if task.done() or key not in desired:
                        task.cancel()
                        retired.append(task)
                        del running[key]
                # Close old sessions before another worker can claim for the same ID.
                await asyncio.gather(*retired, return_exceptions=True)
                for key in desired:
                    if key not in running:
                        task = asyncio.create_task(run_account(base_url, token, credentials, key))
                        running[key] = task
                await asyncio.sleep(10)
        finally:
            for task in running.values():
                task.cancel()
            await asyncio.gather(*running.values(), return_exceptions=True)


async def main():
    opt_in_channels()
    origin = backend_origin()
    token = os.environ["JARVIS_WORKER_TOKEN"]
    if not token.strip():
        raise SystemExit("Invalid worker configuration")
    async with backend_client(origin + "/api/v1/workers/slack/", token) as be:
        async with AsyncMongoClient(os.environ["MONGO_URL"], timeoutMS=10000) as mongo:
            await asyncio.gather(mining_loop(be), supervise_accounts(
                origin + "/api/v1/internal/", token, mongo["jarvis"]["connector_credentials"]))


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
