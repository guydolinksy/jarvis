"""Live XEP-0045 routing for explicitly invited, trusted Cisco rooms."""
import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

import httpx
from slixmpp import JID
from slixmpp.jid import InvalidJID
from slixmpp.exceptions import IqError, IqTimeout

from inbound import CLIENT, DELAY, SID

MUC = "{http://jabber.org/protocol/muc}"
USER = "{http://jabber.org/protocol/muc#user}"
ADMIN = "{http://jabber.org/protocol/muc#admin}"
INFO = "{http://jabber.org/protocol/disco#info}"
ROOT = "/api/v1/internal/jabber/"


def address(value):
    jid = JID(value)
    if not jid.user or len(jid.bare) > 512:
        raise ValueError()
    return jid


def opt_in_rooms():
    try:
        values = json.loads(os.getenv("REQUIRE_OPT_IN_CHANNELS", "[]"))
        if not isinstance(values, list):
            raise ValueError()
        rooms = set()
        for value in values:
            if not isinstance(value, str) or value != value.strip() or "/" in value:
                raise ValueError()
            rooms.add(address(value).bare)
        return frozenset(rooms)
    except (InvalidJID, ValueError, TypeError):
        raise SystemExit("REQUIRE_OPT_IN_CHANNELS must be a JSON array of bare room JIDs") from None


OPT_IN_ROOMS = opt_in_rooms()


class Rooms:
    def __init__(self, receiver, config):
        self.receiver = receiver
        self.xmpp = receiver.xmpp
        self.instance = receiver.instance
        self.domains = config["muc_domains"]
        self.initial = config.get("group_channels", [])
        self.rooms = {}
        self.tasks = set()
        self.refresh_config = asyncio.Event()
        self.running = False
        self.xmpp.add_filter("in", self.inspect)

    def invite(self, value):
        room = address(value)
        if room.resource or room.domain not in self.domains or room.bare in self.rooms:
            return
        worker = Room(self, room.bare)
        self.rooms[room.bare] = worker
        task = asyncio.create_task(worker.run())
        self.tasks.add(task)
        task.add_done_callback(self.finished)

    def finished(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            self.refresh_config.set()

    def inspect(self, stanza):
        if not self.running:
            return stanza
        try:
            xml = stanza.xml
            if xml.tag not in (CLIENT + "message", CLIENT + "presence"):
                return stanza
            source = address(xml.attrib["from"])
            if source.domain not in self.domains or address(xml.attrib["to"]).bare != self.receiver.account:
                return stanza
            if (xml.tag == CLIENT + "message" and not source.resource
                    and xml.find(USER + "x/" + USER + "invite") is not None):
                self.invite(source.bare)
            elif source.bare in self.rooms:
                self.rooms[source.bare].event(source, xml)
        except (KeyError, ValueError, TypeError, InvalidJID):
            pass
        return stanza

    def stop(self):
        self.running = False
        for task in self.tasks:
            task.cancel()

    async def run(self):
        self.running = True
        try:
            for room in self.initial:
                self.invite(room)
            await self.refresh_config.wait()
        finally:
            self.stop()
            await asyncio.gather(*self.tasks, return_exceptions=True)


class Room:
    def __init__(self, manager, room):
        self.manager = manager
        self.receiver = manager.receiver
        self.xmpp = manager.xmpp
        self.room = room
        self.occupants = {}
        self.joined = asyncio.Event()
        self.lost = False
        self.registered = None
        self.refresh_at = 0
        self.refresh_queued = False
        self.pending = asyncio.Queue(maxsize=256)
        self.channel = dict(revision=self.receiver.revision, instance=manager.instance,
                            channel_id=room, channel_type="group", name=room)

    def event(self, source, xml):
        if xml.tag == CLIENT + "presence":
            own = xml.find(USER + "x/" + USER + "status[@code='110']") is not None
            previous = self.occupants.pop(source.full, None)
            if xml.get("type") in ("unavailable", "error"):
                if own or previous == self.receiver.account or xml.get("type") == "error":
                    self.lost = True
                    self.joined.set()
                    self.wake()
                elif self.joined.is_set():
                    self.membership_changed()
                return
            item = xml.find(USER + "x/" + USER + "item")
            if item is not None and item.get("jid"):
                real = address(item.get("jid")).bare
                self.occupants[source.full] = real
                if own and real == self.receiver.account:
                    self.joined.set()
                elif self.joined.is_set() and real != previous:
                    self.membership_changed()
            return
        if (not self.joined.is_set() or self.lost or xml.get("type") != "groupchat"
                or xml.find(DELAY) is not None or xml.find("{jabber:x:delay}x") is not None):
            return
        sender = self.occupants.get(source.full)
        body = xml.findtext(CLIENT + "body", "")
        thread = xml.findtext(CLIENT + "thread") or None
        if (not sender or sender == self.receiver.account or not body.strip()
                or len(body) > 100000 or len(thread or "") > 1024):
            return
        uid = next((s.get("id") for s in xml.findall(SID + "stanza-id")
                    if s.get("by") == self.room and s.get("id")), None)
        origin = xml.find(SID + "origin-id")
        key = (["room", uid] if uid else
               ["sender", sender, (origin.get("id") if origin is not None else None) or xml.get("id")])
        if not key[-1]:
            return
        identity = ["jabber", self.manager.instance, self.receiver.account, self.room, key]
        self.wake(dict(sender=sender, text=body, thread=thread,
                       occurred_at=datetime.now(timezone.utc).isoformat(),
                       message_id=hashlib.sha256(json.dumps(identity).encode()).hexdigest()))

    def membership_changed(self):
        if not self.refresh_queued:
            self.refresh_queued = True
            self.wake()

    def wake(self, event=None):
        try:
            self.pending.put_nowait(event)
        except asyncio.QueueFull:
            self.manager.refresh_config.set()

    async def query(self, namespace, affiliation=None):
        iq = self.xmpp.make_iq_get(ito=self.room)
        query = ET.SubElement(iq.xml, namespace + "query")
        if affiliation:
            ET.SubElement(query, ADMIN + "item", affiliation=affiliation)
        reply = await iq.send(timeout=10)
        payload = reply.xml.find(namespace + "query")
        if reply.xml.get("from") != self.room or payload is None:
            raise ValueError()
        return payload

    async def verify_room(self):
        info = await self.query(INFO)
        features = {node.get("var") for node in info.findall(INFO + "feature")}
        if not {"muc_membersonly", "muc_nonanonymous"} <= features:
            raise ValueError()
        for identity in info.findall(INFO + "identity"):
            if identity.get("category") == "conference":
                self.channel["name"] = (identity.get("name") or self.room)[:512]
                return
        raise ValueError()

    async def members(self):
        await self.verify_room()
        members = set()
        for role in ("member", "admin", "owner"):
            payload = await self.query(ADMIN, role)
            for item in payload:
                if item.tag != ADMIN + "item" or item.get("affiliation") != role:
                    raise ValueError()
                members.add(address(item.attrib["jid"]).bare)
        if self.lost or self.receiver.account not in members or len(members) > 10000:
            raise ValueError()
        return sorted(members)

    async def post(self, route, data):
        if route == "channels":
            data = dict(data, require_opt_in=self.room in OPT_IN_ROOMS)
        response = await self.receiver.api.post(ROOT + route, json=data)
        if response.status_code == 409:
            self.manager.refresh_config.set()
        response.raise_for_status()
        return response.json()

    async def process(self, event):
        delay = 1
        original = None
        while not self.lost:
            try:
                members = await self.members()
                data = dict(self.channel, members=members)
                if (event is None or self.registered != members
                        or asyncio.get_running_loop().time() >= self.refresh_at):
                    await self.post("channels", data)
                    self.registered = members
                    self.refresh_at = asyncio.get_running_loop().time() + 120
                if event is None or self.lost or (original is not None and original != members):
                    return
                original = members
                if event["sender"] not in members or event["sender"] not in self.receiver.verified:
                    return
                result = await self.post("inbound", dict(data, **event))
                if result.get("status") not in ("accepted", "duplicate"):
                    raise ValueError()
                return
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (403, 422) and event is not None:
                    return
                if exc.response.status_code < 500 and exc.response.status_code not in (408, 429):
                    raise
            except (httpx.TransportError, IqTimeout, TimeoutError):
                pass
            await asyncio.sleep(delay)
            delay = min(30, delay * 2)

    async def run(self):
        try:
            await self.verify_room()
            nickname = "Assistant-" + hashlib.sha256(self.receiver.account.encode()).hexdigest()[:10]
            presence = self.xmpp.make_presence(pto=self.room + "/" + nickname)
            ET.SubElement(ET.SubElement(presence.xml, MUC + "x"), MUC + "history", maxstanzas="0")
            presence.send()
            await asyncio.wait_for(self.joined.wait(), 30)
            if not self.lost:
                await self.process(None)
            while not self.lost:
                try:
                    wait = max(0, self.refresh_at - asyncio.get_running_loop().time())
                    event = await asyncio.wait_for(self.pending.get(), wait)
                except TimeoutError:
                    event = None
                if event is None:
                    self.refresh_queued = False
                await self.process(event)
            await self.post("channels", dict(self.channel, members=[]))
        except (IqError, InvalidJID, KeyError, TypeError, ValueError):
            try:
                await self.post("channels", dict(self.channel, members=[]))
            except httpx.HTTPError:
                self.manager.refresh_config.set()
        except (IqTimeout, TimeoutError, httpx.HTTPError):
            self.manager.refresh_config.set()
        finally:
            self.manager.rooms.pop(self.room, None)
