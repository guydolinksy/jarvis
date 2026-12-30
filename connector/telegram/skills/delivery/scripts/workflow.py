"""Deliver scoped private service messages, notices and claimed replies."""
import asyncio
import re
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict

from bot import USER, chunks, numeric
from runtime import INSTANCE, ROOT, backend, check, settings, valid_id, workers
from skills.buttons.scripts.workflow import bind_buttons


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    recipient: str
    instance: str
    account: str
    text: str


async def assistant_send(payload):
    """A chat snapshot can prove staleness, but cannot prove freshness."""
    peer = payload["channel"]
    key = payload["config_id"]
    if (payload["as"] != "assistant" or not valid_id(key)
            or not USER.fullmatch(peer) or not numeric(int(peer))):
        return 422, {"error": "invalid"}
    at = datetime.fromisoformat(payload["at"])
    if at.tzinfo is None:
        return 422, {"error": "invalid"}
    worker = workers.get(key)
    if worker is None:
        return 424, {"error": "freshness_unavailable"}
    async with worker.send_lock, backend(key) as api:
        config = await settings(api)
        bot = worker.bot
        if (workers.get(key) is not worker or bot is None or bot.account == peer
                or bot.account != config["bot_id"] or worker.credential != config["credential_id"]):
            return 424, {"error": "freshness_unavailable"}
        chat = await bot.private_chat(peer)
        await check(worker, api, bot, config)
        pinned = chat.get("pinned_message")
        if pinned:
            source = pinned["chat"]
            date = pinned["date"]
            if (source["type"] == "private" and numeric(source["id"])
                    and source["id"] == chat["id"] and type(date) is int and date > 0
                    and datetime.fromtimestamp(date, timezone.utc) > at):
                return 409, {"error": "stale"}
        # getUpdates is a consumable inbound queue, not a two-way history.
        return 424, {"error": "freshness_unavailable"}


async def send_text(worker, api, bot, config, peer, text, thread=None, *, protect=False,
                    markup=None, links=()):
    """Stop on any uncertain chunk. Partial delivery never authorizes fallback."""
    if not text.strip():
        raise ValueError
    sent = False
    for chunk, entities, final in chunks(text, links):
        await check(worker, api, bot, config)
        final_keyboard = markup if final else None
        status, message_id = await bot.send(peer, chunk, thread, protect=protect,
                                            markup=final_keyboard, entities=entities)
        if status != "success":
            return "unknown" if sent else status
        if final_keyboard:
            await bind_buttons(api, bot, config, peer, message_id, final_keyboard)
        sent = True
        if not final:
            await asyncio.sleep(1)
    return "success"


async def delivery(worker, api, bot, config, claim):
    kind = claim.get("kind", "sender")
    if kind == "verify":
        # Another bot cannot inherit the old bot's private conversation.
        # A peer ID or getChat alone cannot prove historical message ownership.
        return "unknown"
    if kind == "private":
        peer = claim["recipient"]
        if (claim.get("channel_id") not in (None, peer)
                or any(k in claim for k in ("sender", "thread", "channel_type", "message_id"))):
            return "unknown"
        thread = None
    elif kind == "sender":
        peer = claim["sender"]
        if (claim["channel_type"] != "D" or claim["channel_id"] != peer
                or not USER.fullmatch(claim["message_id"])):
            return "unknown"
        thread = claim.get("thread")
    else:
        return "unknown"
    return await send_text(worker, api, bot, config, peer, claim["text"], thread)


async def claim_reply(worker, api, bot, config):
    """Handle one claim under the same lock as HTTP sends and clicks."""
    async with worker.send_lock:
        response = await api.post(ROOT + "/replies/claim", json={"revision": config["revision"]})
        if response.status_code not in (204, 409):
            response.raise_for_status()
            claim = response.json()
            job = claim["id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", job):
                raise ValueError
            status = "unknown"
            try:
                status = await delivery(worker, api, bot, config, claim)
            except Exception:
                print("Telegram delivery withheld or unconfirmed. Skipping retry.", flush=True)
            result = await api.post(ROOT + f"/replies/{job}/result",
                                    json=dict(revision=config["revision"], status=status))
            result.raise_for_status()
            return True
    return False


async def submit(worker, recipient, instance, account, sections):
    async with worker.send_lock:
        bot = worker.bot
        if (bot is None or instance != INSTANCE or account != bot.account
                or not USER.fullmatch(recipient) or not sections):
            return "failure"
        async with backend(worker.config_id) as api:
            config = await settings(api)
            if (workers.get(worker.config_id) is not worker or worker.bot is not bot
                    or config["bot_id"] != account or config["credential_id"] != worker.credential):
                return "failure"
            try:
                for index, (text, links, markup) in enumerate(sections):
                    if index:
                        await asyncio.sleep(1)
                    status = await send_text(worker, api, bot, config, recipient, text,
                                             markup=markup, links=links)
                    if status != "success":
                        return "failure" if not index and status == "unreachable" else "unconfirmed"
            except Exception:
                return "unconfirmed"
            return "success"


async def message(worker, payload):
    data = Message.model_validate(payload)
    if not data.text.strip() or len(data.text) > 100000:
        return "failure"
    return await submit(worker, data.recipient, data.instance, data.account, [(data.text, (), None)])
