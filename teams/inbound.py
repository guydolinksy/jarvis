"""Poll the dedicated account and advance only acknowledged per-chat cursors."""
import json
import os
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import unquote

import httpx

from web import CHAT

ROOT = "/api/v1/internal/teams"


def opt_in_channels():
    try:
        ids = json.loads(os.environ.get("REQUIRE_OPT_IN_CHANNELS", "[]"))
    except json.JSONDecodeError:
        raise SystemExit("REQUIRE_OPT_IN_CHANNELS must be a JSON array of Teams chat IDs") from None
    if not isinstance(ids, list) or not all(isinstance(v, str) and CHAT.fullmatch(v) for v in ids):
        raise SystemExit("REQUIRE_OPT_IN_CHANNELS must be a JSON array of Teams chat IDs")
    return frozenset(ids)


OPT_IN_CHANNELS = opt_in_channels()


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div", "li"):
            self.parts.append("\n")


def content(item):
    if item.get("properties", {}).get("deletetime"):
        return ""
    body = item.get("content") or ""
    if item.get("messagetype") == "Text":
        return body.strip()
    if item.get("messagetype") == "RichText/Html":
        parser = PlainText()
        parser.feed(body)
        parser.close()
        return "".join(parser.parts).strip()
    return ""


def utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError
    return stamp.astimezone(timezone.utc)


async def post(api, route, data):
    response = await api.post(ROOT + "/" + route, json=data)
    response.raise_for_status()
    if response.status_code != 204:
        return response.json()


def key(config, channel, kind):
    return dict(instance="teams", revision=config["revision"], channel_id=channel, channel_type=kind)


async def deliver(api, web, config, verified, channel, snapshot, reply):
    kind, members, name = snapshot
    scope = key(config, channel, kind)
    route = dict(scope, members=[config["username"] if m == web.owner else m for m in members])
    if kind == "D":
        peer = next(m for m in members if m != web.owner)
        route.update(sender=peer, verified_email=await web.peer(peer))
    else:
        route.update(name=name)
    discovery = (dict(route, require_opt_in=channel in OPT_IN_CHANNELS)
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
        if await web.peer(sender) != expected:
            return
        if (await web.chats()).get(channel) != snapshot:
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


async def receive(api, web, config, verified, reply):
    chats = await web.chats()
    groups = {k for k, v in chats.items() if v[0] == "group"}
    for channel in set(config["group_channels"]) - groups:
        await post(api, "channels", dict(key(config, channel, "group"), name=channel, members=[]))
    for channel, snapshot in chats.items():
        try:
            await deliver(api, web, config, verified, channel, snapshot, reply)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (403, 404, 422):
                raise
        except (KeyError, ValueError, TypeError):
            print("Teams chat withheld due to incomplete evidence.", flush=True)
