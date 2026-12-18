"""Direct messages and service-account MAM share one ingestion path."""
import asyncio
import hashlib
import json
import time
from datetime import datetime

import httpx
from slixmpp import JID
from slixmpp.jid import InvalidJID
from slixmpp.exceptions import IqError, IqTimeout

CLIENT = "{jabber:client}"
MAM = "{urn:xmpp:mam:2}"
SID = "{urn:xmpp:sid:0}"
DELAY = "{urn:xmpp:delay}delay"
RSM = "{http://jabber.org/protocol/rsm}"


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError()
    return stamp


class Receiver:
    def __init__(self, api, config, account, xmpp):
        self.api = api
        self.account = account
        self.instance = config["instance"]
        if self.instance != config["host"].lower():
            raise ValueError()
        self.xmpp = xmpp
        self.revision = config["revision"]
        self.cursor = config.get("cursor")
        self.start = timestamp(config["receive_since"])
        # BE has already resolved each direct channel to one current OIDC owner.
        # Reject ambiguous or noncanonical configuration before reading any chats.
        self.allowed = {}
        senders = config["allowed_senders"]
        if not isinstance(senders, list):
            raise ValueError()
        for address in senders:
            jid = JID(address)
            if (not jid.user or jid.bare != address or address == account
                    or address in self.allowed):
                raise ValueError()
            self.allowed[address] = max(self.start, timestamp(config["sender_since"][address]))
        self.live = asyncio.Queue(maxsize=512)
        self.overflow = asyncio.Event()

    def parse(self, msg, forwarded=None, archive_id=None):
        if msg.get("type", "normal") not in ("chat", "normal"):
            return
        if any(child.tag.startswith(("{http://jabber.org/protocol/muc", MAM,
                                     "{urn:xmpp:carbons:", "{urn:xmpp:forward:"))
               for child in msg):
            return
        try:
            sender = JID(msg.attrib["from"]).bare
            if (sender == self.account or sender not in self.allowed
                    or JID(msg.attrib["to"]).bare != self.account):
                return
            delay = (forwarded if forwarded is not None else msg).find(DELAY)
            if forwarded is not None or delay is not None:
                if delay is None or timestamp(delay.get("stamp")) < self.allowed[sender]:
                    return
        except (InvalidJID, KeyError, ValueError, TypeError, OverflowError):
            return
        body = msg.findtext(CLIENT + "body", "")
        thread = msg.findtext(CLIENT + "thread") or None
        if not body.strip() or len(body) > 100000 or len(thread or "") > 1024:
            return
        # The service's XEP-0359 stanza ID corresponds to its MAM result UID.
        stamp = next((s.get("id") for s in msg.findall(SID + "stanza-id")
                      if s.get("by") == self.account and s.get("id")), None)
        origin = msg.find(SID + "origin-id")
        client_id = (origin.get("id") if origin is not None else None) or msg.get("id")
        if stamp or archive_id:
            key = ["archive", stamp or archive_id]
        elif client_id:
            key = ["client", client_id]
        else:
            key = ["live", int(time.time() // 5), thread, body]
        identity = [self.account, sender, key]
        digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        return dict(revision=self.revision, instance=self.instance, channel_type="D",
                    channel_id=sender, sender=sender, members=[self.account, sender],
                    message_id=digest, text=body, thread=thread)

    def receive(self, stanza):
        item = self.parse(stanza.xml)
        if item:
            try:
                self.live.put_nowait(item)
            except asyncio.QueueFull:
                self.overflow.set()

    async def post(self, route, data):
        delay = 1
        while True:
            try:
                result = await self.api.post("/api/v1/internal/jabber/" + route, json=data)
                if route == "inbound":
                    if result.status_code in (403, 422):
                        return
                    if result.status_code == 200 and result.json()["status"] in ("accepted", "duplicate"):
                        return
                elif result.status_code == 204:
                    return
                if result.status_code < 500 and result.status_code not in (408, 429):
                    raise RuntimeError("Refresh Jabber configuration")
            except httpx.TransportError:
                pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def catch_up(self):
        while True:
            paging = {"max": 50}
            if self.cursor:
                paging["after"] = self.cursor
            iq = await self.xmpp["xep_0313"].retrieve(
                start=self.start, rsm=paging, timeout=30)
            fin = iq.xml.find(MAM + "fin")
            if fin is None or fin.get("stable") in ("false", "0"):
                return
            results = iq["mam"]["results"]
            if not results:
                return
            page = []
            for envelope in results:
                source = envelope.xml.get("from")
                if source and source != self.account:
                    return
                result = envelope.xml.find(MAM + "result")
                if result is None or not result.get("id"):
                    return
                forwarded = result.find("{urn:xmpp:forward:0}forwarded")
                if forwarded is None:
                    return
                message = forwarded.find(CLIENT + "message")
                if message is None:
                    return
                page.append((result.get("id"), self.parse(message, forwarded, result.get("id"))))
            last = fin.findtext(RSM + "set/" + RSM + "last")
            if (last != page[-1][0] or last == self.cursor or len(last) > 4096
                    or len(page) > 50 or len(set(key for key, _ in page)) != len(page)):
                return
            for _, item in page:
                if item:
                    await self.post("inbound", item)
            await self.post("cursor", dict(revision=self.revision,
                                           previous=self.cursor, cursor=last))
            self.cursor = last
            if fin.get("complete") in ("true", "1"):
                return

    async def run(self):
        archive = True
        while True:
            if archive:
                try:
                    await self.catch_up()
                except IqError as exc:
                    if exc.condition in ("feature-not-implemented", "service-unavailable",
                                         "forbidden", "item-not-found"):
                        archive = False
                except (IqTimeout, TimeoutError):
                    pass
            deadline = asyncio.get_running_loop().time() + 60
            while True:
                try:
                    async with asyncio.timeout_at(deadline):
                        item = await self.live.get()
                except TimeoutError:
                    break
                await self.post("inbound", item)
                if asyncio.get_running_loop().time() >= deadline:
                    break
