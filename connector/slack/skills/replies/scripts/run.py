import asyncio
import re
from urllib.parse import quote

import httpx

from access import check_existing_dm, mailbox, resolve_recipient
from adapter.web import (
    ChatNotFound, InvalidJob, Unreachable, check_destination, info, open_dm, pages,
    post_reply, slack_get, timestamp,
)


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
    root = None
    if job["thread"] is not None:
        root = timestamp(job["thread"])
        if root > ts:
            raise InvalidJob

    data = await info(slack, "conversations.info", channel=channel)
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

    await post_reply(slack, channel, job["text"], thread=root)


async def verified_peer(slack, cfg, job):
    if not mailbox(job["email"]):
        raise InvalidJob
    peer = job["recipient"]
    if peer is not None and peer not in cfg["_eligible"]:
        # A directory miss alone cannot distinguish ambiguity from deletion.
        if not re.fullmatch(r"[UW][A-Z0-9]{1,63}", peer) or peer == cfg["user_id"]:
            raise InvalidJob
        result = await info(slack, "users.info", user=peer)
        check_destination(result)
        user = result["user"]
        if (result.get("ok") is True and user["id"] == peer
                and user.get("team_id") == cfg["team_id"] and user.get("deleted") is True):
            raise Unreachable
        raise InvalidJob
    return resolve_recipient(cfg, job)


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
            await post_reply(slack, channel, job["text"])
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
