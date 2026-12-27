"""Bind private welcome posts and project authoritative click state."""
import asyncio
import re

import httpx

from bot import CALLBACK_ID, keyboard, numeric
from runtime import ROOT, check

ACTION = re.compile(r"[A-Za-z0-9_-]{44}")


def callback_target(query, account):
    """An inline, inaccessible, forwarded or non-private post cannot prove a DM."""
    sender, message, data = query.get("from"), query.get("message"), query.get("data")
    if (not isinstance(sender, dict) or not isinstance(message, dict)
            or not isinstance(data, str) or not ACTION.fullmatch(data)
            or "inline_message_id" in query or "game_short_name" in query
            or any(k in message for k in ("forward_origin", "sender_chat", "business_connection_id",
                                          "via_bot"))):
        return None
    peer, chat, author = sender.get("id"), message.get("chat"), message.get("from")
    if (sender.get("is_bot") is not False or not numeric(peer) or str(peer) == account
            or not isinstance(chat, dict) or chat.get("type") != "private"
            or not numeric(chat.get("id")) or chat["id"] != peer
            or not isinstance(author, dict) or author.get("is_bot") is not True
            or not numeric(author.get("id")) or str(author["id"]) != account
            or not numeric(message.get("date")) or not numeric(message.get("message_id"))):
        return None
    return dict(bot_id=account, chat_id=str(peer), sender=str(peer),
                message_id=str(message["message_id"]), callback_id=query["id"], callback_data=data)


async def bind_buttons(api, bot, config, peer, message_id, markup):
    # Retrying this exact binding is idempotent. Never retry the welcome.
    payload = dict(revision=config["revision"], bot_id=bot.account, chat_id=peer,
                   message_id=message_id, callback_data=markup["inline_keyboard"][0][0]["callback_data"])
    for attempt in range(2):
        try:
            response = await api.post(ROOT + "/buttons/bind", json=payload)
            if response.status_code == 204:
                return
            if response.status_code < 500:
                break
        except httpx.TransportError:
            if attempt:
                raise
    raise ValueError


async def acknowledge(bot, callback_id):
    # Stop Telegram's progress indicator without asserting that a click was valid.
    try:
        async with asyncio.timeout(4):
            await bot.acknowledge(callback_id)
    except Exception:
        print("Telegram callback acknowledgement unavailable.", flush=True)


def edit_backoff(error):
    """Limit time holding the per-bot lock. Never shorten a Telegram cooldown."""
    if not isinstance(error, httpx.HTTPStatusError):
        return 1
    response = error.response
    if response.status_code == 429:
        try:
            delay = response.json()["parameters"]["retry_after"]
        except (ValueError, KeyError, TypeError):
            return None
        return delay if type(delay) is int and 1 <= delay <= 5 else None
    return 1 if response.status_code >= 500 or response.status_code == 408 else None


async def reconcile_keyboard(worker, api, bot, config, target, state):
    # Never edit from the callback message's potentially stale reply_markup.
    # A newer version can only have fewer buttons. Reconcile even duplicates.
    corrected = False
    while True:
        version = state["version"]
        if type(version) is not int or version < 0:
            raise ValueError
        buttons = state["buttons"]
        if any(not ACTION.fullmatch(button["callback_data"]) for button in buttons):
            raise ValueError
        markup = keyboard(buttons)
        if any(button["callback_data"] == target["callback_data"] for button in buttons):
            raise ValueError
        await check(worker, api, bot, config)
        failed = False
        delay = None
        try:
            await bot.edit_keyboard(target, markup)
        except Exception as exc:
            failed = True
            delay = None if corrected else edit_backoff(exc)
            print("Telegram keyboard edit unconfirmed.", flush=True)
            if delay is not None:
                await asyncio.sleep(delay)
                corrected = True
        # Fetch after the cooldown. Never reapply a locally cached keyboard,
        # even when a timeout may have followed a successful edit.
        response = await api.post(ROOT + "/buttons/state", json=target)
        current = response.raise_for_status().json()
        if failed and delay is None:
            return
        if type(current["version"]) is not int or current["version"] < version:
            raise ValueError
        if current["version"] == version:
            if not failed:
                return
            if current["buttons"] != buttons:
                raise ValueError
        elif len(current["buttons"]) >= len(buttons):
            raise ValueError
        state = current


async def callback(worker, api, bot, config, query):
    if not isinstance(query, dict):
        return
    callback_id = query.get("id")
    if not isinstance(callback_id, str) or not CALLBACK_ID.fullmatch(callback_id):
        return
    ack = asyncio.create_task(acknowledge(bot, callback_id))
    try:
        target = callback_target(query, bot.account)
        if not target:
            return
        target["revision"] = config["revision"]
        async with worker.send_lock:
            # The welcome send holds this lock through binding. Only BE may
            # consume the capability and submit the stored name as a turn.
            response = await api.post(ROOT + "/buttons/click", json=target)
            if response.status_code in (403, 422):
                return
            state = response.raise_for_status().json()
            try:
                if type(state["accepted"]) is not bool:
                    raise ValueError
                await reconcile_keyboard(worker, api, bot, config, target, state)
            except Exception:
                # Consumption committed. A failed projection cannot resubmit a turn.
                print("Telegram keyboard reconciliation unavailable.", flush=True)
    finally:
        await ack
