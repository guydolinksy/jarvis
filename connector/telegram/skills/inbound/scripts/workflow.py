"""Validate private updates, submit receipts and protect linking notices."""
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from bot import numeric
from runtime import INSTANCE, ROOT
from skills.delivery.scripts.workflow import send_text

START = re.compile(r"/start(?:@([A-Za-z0-9_]+))?(?:[ \t]+([A-Za-z0-9_-]{43}))?", re.I | re.ASCII)
LINK_IN_TEXT = re.compile(
    r"(?:/start(?:@[A-Za-z0-9_]+)?\s+|[?&]start=)[A-Za-z0-9_-]{43}", re.I | re.ASCII)


@dataclass(frozen=True)
class Message:
    peer: str
    message_id: str
    occurred: datetime
    text: str = field(repr=False)
    nonce: str | None = field(repr=False)
    thread: str | None


def private_message(update, username):
    item = update.get("message")
    if not isinstance(item, dict):
        return None
    chat, sender = item.get("chat"), item.get("from")
    if not isinstance(chat, dict) or not isinstance(sender, dict):
        return None
    peer = sender.get("id")
    text, mid, date = item.get("text"), item.get("message_id"), item.get("date")
    topic = item.get("message_thread_id")
    if (chat.get("type") != "private" or not numeric(peer) or not numeric(chat.get("id"))
            or chat["id"] != peer or sender.get("is_bot") is not False
            or any(k in item for k in ("sender_chat", "business_connection_id", "via_bot"))
            or not numeric(mid) or not numeric(date) or date > 253402300799
            or not isinstance(text, str) or not text.strip()
            or (topic is not None and not numeric(topic))
            or (item.get("is_topic_message") and topic is None)):
        return None
    nonce = None
    if re.match(r"/start(?:@|\s|$)", text.lstrip(), re.I):
        command = START.fullmatch(text.strip())
        if (not command or "forward_origin" in item
                or (command[1] and command[1].casefold() != username.casefold())):
            return None
        nonce = command[2]
        text = "/start"
    elif LINK_IN_TEXT.search(text):
        # A pasted linking URL or quoted command is neither proof nor a prompt.
        return None
    return Message(str(peer), str(mid), datetime.fromtimestamp(date, timezone.utc),
                   text, nonce, str(topic) if topic else None)


async def inbound(worker, api, bot, config, update, username, since):
    message = private_message(update, username)
    if not message or message.peer == bot.account or message.occurred < since.replace(microsecond=0):
        return
    data = dict(revision=config["revision"], instance=INSTANCE, channel_type="D",
                members=[bot.account, message.peer], sender=message.peer, channel_id=message.peer,
                message_id=message.message_id, occurred_at=message.occurred.isoformat(),
                text="/start " + message.nonce if message.nonce else message.text)
    if message.thread:
        data["thread"] = message.thread
    response = await api.post(ROOT + "/inbound", json=data)
    if response.status_code in (403, 422):
        # Binding conflicts and expired links are permanent. Do not echo
        # backend details, fall back to standalone, or hold the bot queue.
        return
    result = response.raise_for_status().json()
    if result["status"] == "duplicate":
        return
    if result["status"] != "accepted":
        raise ValueError
    # Only the accepted receipt authorizes the one-time notice. A link code
    # stays in the initiating bot's private chat and original topic.
    notice = result.get("notice") or result.get("walk_in_error")
    if isinstance(notice, str) and notice.strip():
        try:
            async with worker.send_lock:
                status = await send_text(worker, api, bot, config, message.peer, notice,
                                         message.thread, protect=message.nonce is not None)
                if status != "success":
                    raise ValueError
        except Exception:
            print("Telegram private notice withheld or unconfirmed.", flush=True)
