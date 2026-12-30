"""Fixed-origin Telegram Bot API. Never expose request URLs or API errors."""
import re

import httpx

USER = re.compile(r"[1-9][0-9]{0,15}")
USERNAME = re.compile(r"[A-Za-z0-9_]{5,32}")
CALLBACK_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
BUTTONS_PER_POST = 100


def numeric(value):
    return type(value) is int and 0 < value < 2**52


def keyboard(buttons):
    """Encode one button per row within Telegram callback limits."""
    if not isinstance(buttons, list) or len(buttons) > BUTTONS_PER_POST:
        raise ValueError
    rows, seen = [], set()
    for button in buttons:
        name, token = button["text"], button["callback_data"]
        if (not isinstance(name, str) or not name.strip() or not isinstance(token, str)
                or not 1 <= len(token.encode("utf-8")) <= 64
                or token in seen):
            raise ValueError
        seen.add(token)
        rows.append([dict(text=name, callback_data=token)])
    return {"inline_keyboard": rows}


def chunks(text, links):
    """Keep complete link labels and local UTF-16 offsets in each Telegram message."""
    raw = memoryview(text.rstrip().encode("utf-16-le"))
    start = index = 0
    while start * 2 < len(raw):
        end = min(start + 4096, len(raw) // 2)
        entities = []
        while index < len(links) and links[index]["offset"] < end:
            link = links[index]
            if len(entities) == 100 or link["offset"] + link["length"] > end:
                end = link["offset"]
                break
            entities.append(dict(link, offset=link["offset"] - start))
            index += 1
        # A split surrogate pair belongs entirely to the next message.
        chunk = raw[start * 2:end * 2].tobytes().decode("utf-16-le", "ignore")
        if not chunk:
            raise ValueError
        start += len(chunk.encode("utf-16-le")) // 2
        if chunk.strip():
            yield chunk, entities, start * 2 == len(raw)


class Bot:
    def __init__(self, http: httpx.AsyncClient, token, account):
        if not USER.fullmatch(account) or not re.fullmatch(account + r":[A-Za-z0-9_-]+", token):
            raise ValueError
        self.http = http
        self.account = account
        self._root = "https://api.telegram.org/bot" + token + "/"

    async def call(self, method, **payload):
        response = await self.http.post(self._root + method, json=payload)
        response.raise_for_status()
        data = response.json()
        if data["ok"] is not True:
            raise ValueError
        return data["result"]

    async def identify(self):
        me = await self.call("getMe")
        if (me.get("is_bot") is not True or not numeric(me["id"])
                or str(me["id"]) != self.account or not USERNAME.fullmatch(me["username"])):
            raise ValueError
        return me["username"]

    async def private_chat(self, peer):
        chat = await self.call("getChat", chat_id=int(peer))
        if (chat["type"] != "private" or not numeric(chat["id"])
                or str(chat["id"]) != peer):
            raise ValueError
        return chat

    async def updates(self, offset, *, timeout):
        items = await self.call("getUpdates", offset=offset, timeout=timeout,
                                limit=50, allowed_updates=["message", "callback_query"])
        if not isinstance(items, list):
            raise ValueError
        return items

    async def acknowledge(self, callback_id):
        await self.call("answerCallbackQuery", callback_query_id=callback_id)

    async def edit_keyboard(self, target, markup):
        result = await self.call("editMessageReplyMarkup", chat_id=int(target["chat_id"]),
                                 message_id=int(target["message_id"]), reply_markup=markup)
        if (result["chat"]["type"] != "private" or str(result["chat"]["id"]) != target["chat_id"]
                or str(result["message_id"]) != target["message_id"]):
            raise ValueError

    async def send(self, peer, text, thread=None, *, protect=False, markup=None, entities=()):
        if (not USER.fullmatch(peer) or peer == self.account or not numeric(int(peer))
                or not isinstance(text, str) or not text.strip()):
            raise ValueError
        payload = dict(chat_id=int(peer), text=text, link_preview_options={"is_disabled": True})
        if entities:
            payload["entities"] = entities
        if protect:
            payload["protect_content"] = True
        if markup:
            payload["reply_markup"] = markup
        if thread is not None:
            if not USER.fullmatch(thread) or not numeric(int(thread)):
                raise ValueError
            payload["message_thread_id"] = int(thread)
        try:
            sent = await self.call("sendMessage", **payload)
        except httpx.HTTPStatusError as exc:
            response = exc.response
            if response.status_code in (400, 403):
                error = response.json()
                if error.get("ok") is False and error.get("error_code") == response.status_code:
                    reason = error.get("description")
                    if reason in ("Forbidden: bot was blocked by the user",
                                  "Forbidden: user is deactivated",
                                  "Forbidden: bot can't initiate conversation with a user",
                                  "Bad Request: chat not found"):
                        return "unreachable", None
            return "unknown", None
        if (sent["chat"]["type"] == "private" and sent["chat"]["id"] == int(peer)
                and numeric(sent["message_id"])
                and (thread is None or sent.get("message_thread_id") == int(thread))):
            return "success", str(sent["message_id"])
        return "unknown", None
