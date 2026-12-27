"""Claim, authorize and settle private replies once per job."""
import re

import httpx

from auth import InteractionRequired
from backend import ROOT
from skills.continuity.scripts.continuity import verify_dm
from skills.directory.scripts.directory import chats, direct, mail, peer, resolve, still_current
from web import CHAT, MESSAGE


async def deliver_dm_reply(worker, session, config, verified, claim):
    _, web, _ = session
    channel, sender = claim["channel_id"], claim["sender"]
    text = claim["text"]
    # Supported Teams chats are themselves threads. Inbound never sets a subthread.
    if (claim["thread"] is not None or not claim["id"] or not MESSAGE.fullmatch(claim["message_id"])
            or claim["channel_type"] != "D" or not CHAT.fullmatch(channel)
            or sender == web.owner or sender not in verified
            or not isinstance(text, str) or not text.strip()):
        raise ValueError
    if await peer(web, sender) != verified[sender]:
        raise ValueError
    chat = (await chats(web, checking=channel)).get(channel)
    if chat is not None and chat[:2] != ("D", sorted([web.owner, sender])):
        raise ValueError
    if not await still_current(worker, session, config):
        raise ValueError
    if chat is None:
        return "chat_not_found"
    return await send_reply(web, channel, text)


async def send_reply(web, channel, text):
    # Leave room for Teams metadata and keep a single plain-text send without mentions.
    encoded = text.encode("utf-8")
    if len(encoded) > 24000:
        text = encoded[:23960].decode("utf-8", errors="ignore") + "\n[Reply truncated]"
    try:
        await web.send(channel, text)
    except httpx.HTTPStatusError as exc:
        if (exc.request.method == "POST" and str(exc.request.url) == web.messages(channel)
                and exc.response.status_code in (400, 403, 404, 410)):
            error = exc.response.json()
            code = error.get("error", error).get("code")
            if code in ("ChatNotFound", "ConversationNotFound", "ThreadNotFound"):
                return "chat_not_found"
            if code in ("RecipientBlocked", "RecipientNotFound", "UserBlockedMessageException"):
                return "unreachable"
        return "unknown"
    return "success"


async def private_delivery(worker, session, config, verified, claim):
    _, web, account = session
    address = mail(claim["email"])
    recipient, text = claim["recipient"], claim["text"]
    if (address == account[0]
            or not isinstance(text, str) or not text.strip()
            or any(key in claim for key in ("channel_type", "thread", "sender", "message_id"))):
        return "unknown"
    # Missing or ambiguous profile rows alone do not prove the account is gone.
    try:
        native = (await resolve(web, [address])).get(address)
        if (not native or native == web.owner or verified.get(native) != address
                or (recipient is not None and recipient != native)):
            return "unknown"
        channel = claim.get("channel_id")
        if channel is None:
            # Unbound onboarding-route jobs may open a DM.
            channel = await direct(web, native)
        elif not CHAT.fullmatch(channel):
            return "unknown"
        expected = sorted([web.owner, native])
        roster = await chats(web, checking=channel, lookup_peer=native)
        if not await still_current(worker, session, config):
            return "unknown"
        if channel not in roster and claim.get("channel_id") is not None:
            return "chat_not_found"
        matches = [key for key, chat in roster.items() if chat[:2] == ("D", expected)]
        if matches != [channel]:
            return "unknown"
        return await send_reply(web, channel, text)
    except httpx.HTTPStatusError as exc:
        # Generic authorization failures and missing chats can be transient.
        url = str(exc.request.url).partition("?")[0]
        if (exc.response.status_code in (400, 403, 404) and exc.request.method == "POST"
                and (url == web.profile or url.startswith(web.service))):
            code = exc.response.json().get("error", {}).get("code")
            if code in ("RecipientBlocked", "RecipientNotFound", "UserBlockedMessageException"):
                return "unreachable"
        return "unknown"


async def report_job(worker, session, config, verified, claim):
    api, _, _ = session
    job = claim["id"]
    if not isinstance(job, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", job):
        raise ValueError
    result = {"revision": config["revision"], "status": "unknown"}
    try:
        if claim.get("kind") == "verify":
            result["status"], channel = await verify_dm(worker, session, config, verified, claim)
            if channel is not None:
                result["channel_id"] = channel
        elif claim.get("kind") == "private":
            result["status"] = await private_delivery(worker, session, config, verified, claim)
        else:
            result["status"] = await deliver_dm_reply(worker, session, config, verified, claim)
        if result["status"] == "chat_not_found":
            result["status"] = "unreachable"
            if claim.get("kind") != "private" or claim.get("channel_id") is not None:
                result["reason"] = "chat_not_found"
    finally:
        try:
            response = await api.post(ROOT + f"/replies/{job}/result", json=result)
            response.raise_for_status()
        except httpx.HTTPError:
            print("Teams job result unconfirmed. Skipping retry.", flush=True)


async def drain_replies(worker, session, config, verified):
    api, _, _ = session
    # Bound work per poll so a busy queue cannot starve inbound messages.
    for _ in range(8):
        async with worker.send_lock:
            if worker.active is not session or not worker.registered():
                return
            try:
                response = await api.post(ROOT + "/replies/claim", json={"revision": config["revision"]})
                if response.status_code == 204:
                    return
                if response.status_code == 409:
                    # Discard this snapshot and refresh on the next bounded poll.
                    raise RuntimeError("Stale Teams routing revision")
                if response.status_code != 200:
                    raise ValueError
            except (httpx.HTTPError, ValueError):
                print("Teams reply claim unavailable.", flush=True)
                return
            try:
                claim = response.json()
                if claim.get("kind") in (None, "sender", "private", "verify"):
                    await report_job(worker, session, config, verified, claim)
            except InteractionRequired:
                raise
            except Exception:
                print("Teams reply withheld or unconfirmed. Skipping retry.", flush=True)
