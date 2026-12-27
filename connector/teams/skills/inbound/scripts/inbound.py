"""Discover chats, admit verified events and checkpoint accepted messages."""
from datetime import datetime, timezone
from urllib.parse import unquote

import httpx

from auth import InteractionRequired
from backend import post, settings
from inbound import content
from skills.directory.scripts.directory import chats, identity, peer


async def reply_walk_in(worker, session, channel, sender, email, text):
    api, web, account = session
    async with worker.send_lock:
        if worker.active is not session or not worker.registered():
            return
        if sender == web.owner or await peer(web, sender) != email:
            return
        chat = (await chats(web)).get(channel)
        if not chat or chat[:2] != ("D", sorted([web.owner, sender])):
            return
        latest = await settings(api)
        if not latest or identity(latest) != account:
            return
        # Authorization is for this inbound DM only. Never resolve a new destination.
        try:
            await web.send(channel, text)
        except InteractionRequired:
            raise
        except Exception:
            print("Teams walk-in reply unconfirmed. Skipping retry.", flush=True)


def utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError
    return stamp.astimezone(timezone.utc)


def key(config, channel, kind):
    return dict(instance="teams", revision=config["revision"], channel_id=channel, channel_type=kind)


async def deliver(api, web, config, verified, channel, snapshot, reply, opt_in):
    kind, members, name = snapshot
    scope = key(config, channel, kind)
    route = dict(scope, members=[config["username"] if m == web.owner else m for m in members])
    if kind == "D":
        sender_id = next(m for m in members if m != web.owner)
        route.update(sender=sender_id, verified_email=await peer(web, sender_id))
    else:
        route.update(name=name)
    discovery = (dict(route, require_opt_in=channel in opt_in)
                 if kind == "group" else route)
    state = await post(api, "channels", discovery)
    since = max(utc(config["receive_since"]), utc(state["since"]))
    previous = state["cursor"]
    floor = max(int(since.timestamp() * 1000), int(previous or 0))
    for item in await web.history(channel, floor):
        message = str(item["id"])
        sender = unquote(item.get("from", "").rsplit("/", 1)[-1]).lower()
        if int(message) <= int(previous or 0) or sender == web.owner or sender not in members:
            continue
        body = content(item)
        if not body:
            continue
        occurred = utc(item["originalarrivaltime"])
        if occurred < since:
            continue
        expected = route["verified_email"] if kind == "D" else verified.get(sender)
        if not expected:
            continue
        if await peer(web, sender) != expected:
            return
        if (await chats(web)).get(channel) != snapshot:
            return
        result = await post(api, "inbound", dict(route, sender=sender, message_id=message,
                                                 text=body, occurred_at=occurred.isoformat()))
        if result["status"] not in ("accepted", "duplicate"):
            raise ValueError
        error = result.get("walk_in_error")
        if (kind == "D" and result["status"] == "accepted" and isinstance(error, str)
                and error.strip() and len(error) <= 4000):
            await reply(channel, sender, expected, error)
        await post(api, "cursor", dict(scope, previous=previous, cursor=message))
        previous = message


async def receive(api, web, config, verified, reply, opt_in):
    roster = await chats(web)
    groups = {k for k, v in roster.items() if v[0] == "group"}
    for channel in set(config["group_channels"]) - groups:
        await post(api, "channels", dict(key(config, channel, "group"), name=channel, members=[]))
    for channel, snapshot in roster.items():
        try:
            await deliver(api, web, config, verified, channel, snapshot, reply, opt_in)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (403, 404, 422):
                raise
        except (KeyError, ValueError, TypeError):
            print("Teams chat withheld due to incomplete evidence.", flush=True)
