"""Bind service sends to the selected account and a unique direct chat."""
from pydantic import BaseModel, ConfigDict

from backend import settings
from skills.directory.scripts.directory import chats, direct, identity, mail, publish, resolve, still_current


class Unconfirmed(Exception):
    pass


async def submit(worker, recipient, text, thread, expected=None, *, rich_text=False):
    if not text.strip() or not thread.strip() or len(thread) > 1024 or len(text) > 100000:
        raise ValueError
    target = mail(recipient)
    # Bind to the worker selected at HTTP ingress, including across ID reuse.
    async with worker.send_lock:
        current = worker.active
        if current is None or not worker.registered():
            raise ValueError
        api, web, account = current
        config = await settings(api)
        if (config is None or identity(config) != account
                or target == account[0] or (expected and expected != ("teams", account[0]))):
            raise ValueError
        config, verified = await publish(api, web, config)
        native = (await resolve(web, [target]))[target]
        if native == web.owner or (expected and verified.get(native) != target):
            raise ValueError
        channel = await direct(web, native)
        if (await chats(web))[channel][:2] != ("D", sorted([web.owner, native])):
            raise ValueError
        if not await still_current(worker, current, config):
            raise ValueError
        try:
            message_id = await web.send(channel, text, rich_text=rich_text)
        except Exception:
            raise Unconfirmed from None
        return {"recipient": native, "channel_id": channel, "message_id": message_id}


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    recipient: str
    text: str
    thread: str = "onboarding"


async def message(worker, body):
    request = Message.model_validate_json(body)
    await submit(worker, request.recipient, request.text, request.thread)
