"""Claim a private or direct reply once and report its observed outcome."""
import asyncio
import re

import httpx
from slixmpp import JID

from configuration import same_config, settings
from skills.continuity.scripts.run import existing_dm, verify_dm
from skills.directory.scripts.run import NoDirectoryMatch, lookup, mail
from transport import bare, chat


async def send_direct_reply(receiver, reply):
    sender = reply["sender"]
    target = reply["channel_id"]
    thread = reply["thread"]
    text = reply["text"]
    if (not all(isinstance(value, str) and value.strip() for value in
                (reply["id"], reply["message_id"], sender, target, text))
            or sender not in receiver.sender_since or sender == receiver.account
            or (thread is not None and (not isinstance(thread, str) or len(thread) > 1024))
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", text + (thread or ""))):
        raise ValueError()

    if (reply["channel_type"] != "D" or target != sender
            or JID(target).domain in receiver.config["muc_domains"]):
        raise ValueError()

    email = receiver.verified[sender][1]
    try:
        if await lookup(receiver.xmpp, receiver.config, email, report_empty=True) != sender:
            return "unknown"
    except NoDirectoryMatch:
        latest = await settings(receiver.api)
        if receiver.can_reply() and same_config(receiver.config, latest):
            return "unreachable"
        return "unknown"
    latest = await settings(receiver.api)
    if not same_config(receiver.config, latest) or not receiver.can_reply():
        raise ValueError()

    # One plain body, no rich content, mention references or follow-up chunks.
    if len(text) > 4000:
        text = text[:3999] + "…"
    message = chat(receiver.xmpp, target, text, thread)
    return await receiver.receipts.submit_reply(message, target)


async def send_private(receiver, reply):
    if set(reply) - {"channel_id"} != {"kind", "id", "recipient", "email", "text"}:
        return "unknown"
    pinned = "channel_id" in reply
    peer = reply["recipient"]
    if pinned:
        # The pin is the only destination. Directory results can confirm it
        # but cannot select another JID or downgrade to onboarding delivery.
        target = reply["channel_id"]
        if not isinstance(target, str) or not target or peer not in (None, target):
            return "unknown"
        peer = target
    email = mail(reply["email"])
    text = reply["text"]
    if (not email or not isinstance(text, str) or not text.strip()
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", text)
            or (peer is not None and (bare(peer) != peer or peer == receiver.account
                                      or JID(peer).domain != receiver.domain
                                      or JID(peer).domain in receiver.config["muc_domains"]))):
        return "unknown"

    if peer is not None and any(
            (jid == peer) != (bound_email == email)
            for jid, (_, bound_email) in receiver.verified.items()):
        return "unknown"

    # Only an explicit zero-row directory result can signal a missing account.
    # An ambiguous match, unavailable search or changed binding cannot.
    try:
        address = await lookup(receiver.xmpp, receiver.config, email, report_empty=True)
    except NoDirectoryMatch:
        latest = await settings(receiver.api)
        if receiver.can_reply() and same_config(receiver.config, latest):
            return "unreachable"
        return "unknown"

    if (not address or (peer is not None and peer != address)
            or receiver.verified.get(address, (None, None))[1] != email):
        return "unknown"
    if pinned:
        if not await existing_dm(receiver, peer, None):
            return "unknown"
        address = peer
    latest = await settings(receiver.api)
    if not same_config(receiver.config, latest) or not receiver.can_reply():
        return "unknown"
    body = text if len(text) <= 4000 else text[:3999] + "…"
    message = chat(receiver.xmpp, address, body)
    return await receiver.receipts.submit_reply(message, address)


async def report_result(receiver, reply):
    job = reply["id"]
    if not isinstance(job, str) or not re.fullmatch(r"[A-Za-z0-9_:-]+", job):
        raise ValueError()
    try:
        if "kind" not in reply:
            status = await send_direct_reply(receiver, reply)
        elif reply["kind"] == "verify":
            status = await verify_dm(receiver, reply)
        elif reply["kind"] == "private":
            status = await send_private(receiver, reply)
        else:
            return
    except Exception:
        status = "unknown"
    payload = {"revision": receiver.revision, "status": status}
    if status == "chat_not_found":
        payload["status"] = "unreachable"
        if "kind" not in reply or "channel_id" in reply:
            payload["reason"] = "chat_not_found"
    if reply.get("kind") == "verify" and status == "success" and reply["channel_id"] is None:
        # A Cisco DM has exactly one channel per peer on this bound account.
        payload["channel_id"] = reply["recipient"]
    result = await receiver.api.post(f"/api/v1/internal/jabber/replies/{job}/result", json=payload)
    if result.status_code != 409:
        result.raise_for_status()
    return result.status_code


async def replies(receiver):
    delay = 1
    while receiver.can_reply():
        try:
            response = await receiver.api.post("/api/v1/internal/jabber/replies/claim",
                                               json={"revision": receiver.revision})
            if response.status_code == 409:
                return  # End the session and refresh its configuration.
            if response.status_code not in (200, 204):
                raise ValueError()
        except (httpx.HTTPError, ValueError):
            await asyncio.sleep(delay)
            delay = min(30, delay * 2)
            continue
        delay = 1
        if response.status_code == 204:
            await asyncio.sleep(1)
            continue
        # Claim consumes the item. No delivery failure may replay it.
        try:
            reply = response.json()
            if await report_result(receiver, reply) == 409:
                return
        except Exception:
            print("Jabber reply rejected or unconfirmed. No retry.", flush=True)
