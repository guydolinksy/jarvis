"""Direct messages and service-account MAM share one ingestion path."""
import asyncio
import hashlib
import json
import time
from uuid import uuid4
from xml.etree import ElementTree as ET
from datetime import datetime, timezone

import httpx
from slixmpp import JID
from slixmpp.jid import InvalidJID
from slixmpp.exceptions import IqError, IqTimeout

from directory import discover

CLIENT = "{jabber:client}"
MAM = "{urn:xmpp:mam:2}"
SID = "{urn:xmpp:sid:0}"
DELAY = "{urn:xmpp:delay}delay"
RECEIPTS = "{urn:xmpp:receipts}"
STANZAS = "{urn:ietf:params:xml:ns:xmpp-stanzas}"
RSM = "{http://jabber.org/protocol/rsm}"


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError()
    return stamp


class Receiver:
    def __init__(self, api, config, account, xmpp, can_reply):
        self.api = api
        self.can_reply = can_reply
        self.account = account
        self.config = config
        self.domain = JID(account).domain
        self.instance = config["instance"]
        if self.instance != config["host"].lower():
            raise ValueError()
        self.xmpp = xmpp
        self.revision = config["revision"]
        self.cursor = config.get("cursor")
        self.start = timestamp(config["receive_since"])
        self.verified = config["verified"]
        # Reject ambiguous or noncanonical configuration before reading any chats.
        self.sender_since = {}
        senders = config["allowed_senders"]
        if not isinstance(senders, list):
            raise ValueError()
        for address in senders:
            jid = JID(address)
            if (not jid.user or jid.bare != address or address == account
                    or address not in self.verified or address in self.sender_since):
                raise ValueError()
            self.sender_since[address] = max(self.start, timestamp(config["sender_since"][address]))
        self.live = asyncio.Queue(maxsize=512)
        self.overflow = asyncio.Event()

        self.pending_reply = None
        self.xmpp.add_filter("in", self.reply_outcome)

    def reply_outcome(self, stanza):
        if self.pending_reply is None or stanza.xml.tag != CLIENT + "message":
            return stanza
        token, peer, outcome = self.pending_reply
        xml = stanza.xml
        if outcome.done() or xml.get("to") not in (self.account, self.xmpp.boundjid.full):
            return stanza
        source = xml.get("from", "")
        if xml.get("type") == "error" and xml.get("id") == token:
            if source not in (peer, self.domain):
                return stanza
            error = xml.find(CLIENT + "error")
            # Only a server's permanent rejection of this new bare-JID
            # message identifies a missing destination. No reply references.
            missing = (error is not None and error.get("type") == "cancel"
                       and error.get("by", source) == self.domain
                       and error.find(STANZAS + "item-not-found") is not None)
            outcome.set_result("chat_not_found" if missing else "unknown")
        elif (xml.get("type", "normal") in ("chat", "normal")
              and source.split("/", 1)[0] == peer):
            receipt = xml.find(RECEIPTS + "received")
            if receipt is not None and receipt.get("id") == token:
                outcome.set_result("success")
        return stanza

    async def submit_reply(self, message, peer):
        # The session's claim loop processes one job at a time.
        token = uuid4().hex
        message["id"] = token
        ET.SubElement(message.xml, RECEIPTS + "request")
        outcome = asyncio.get_running_loop().create_future()
        self.pending_reply = (token, peer, outcome)
        try:
            message.send()
            return await asyncio.wait_for(outcome, 5)
        except TimeoutError:
            return "unknown"
        finally:
            self.pending_reply = None

    def parse(self, msg, forwarded=None, archive_id=None, *, evidence_only=False):
        if msg.get("type", "normal") not in ("chat", "normal"):
            return
        if any(child.tag.startswith(("{http://jabber.org/protocol/muc", MAM,
                                     "{urn:xmpp:carbons:", "{urn:xmpp:forward:"))
               for child in msg):
            return
        try:
            peer = JID(msg.attrib["from"])
            sender = peer.bare
            if (not peer.user or len(sender) > 512 or peer.domain != self.domain
                    or peer.domain in self.config["muc_domains"] or sender == self.account
                    or JID(msg.attrib["to"]).bare != self.account):
                return
            delay = (forwarded if forwarded is not None else msg).find(DELAY)
            if forwarded is not None and delay is None:
                return
            occurred = (timestamp(delay.get("stamp")).astimezone(timezone.utc)
                        if delay is not None else datetime.now(timezone.utc))
            if not evidence_only and occurred < self.sender_since.get(sender, self.start):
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
                    message_id=digest, text=body, thread=thread, occurred_at=occurred.isoformat())

    def receive(self, stanza):
        item = self.parse(stanza.xml)
        if item:
            try:
                self.live.put_nowait(item)
            except asyncio.QueueFull:
                self.overflow.set()

    async def deliver(self, item):
        sender = item["sender"]
        if sender in self.verified:
            item["verified_email"] = self.verified[sender][1]
        else:
            try:
                email = await discover(self.xmpp, self.config, sender)
            except IqError as exc:
                if exc.iq["error"]["type"] == "wait":
                    raise
                return
            if not email:
                return
            item["verified_email"] = email
        reply = await self.post("inbound", item)
        if (not isinstance(reply, str) or not reply.strip() or len(reply) > 4000
                or item["channel_type"] != "D" or item["channel_id"] != sender
                or item["members"] != [self.account, sender] or not self.can_reply()):
            return
        # The accepted DM authorizes only this reply. Keep it outside HTTP retries.
        try:
            message = self.xmpp.make_message(mto=sender, mbody=reply, mtype="chat")
            if item["thread"]:
                message["thread"] = item["thread"]
            message.send()
        except Exception:
            print("Jabber walk-in reply unconfirmed. No retry.", flush=True)

    async def post(self, route, data):
        delay = 1
        while True:
            try:
                result = await self.api.post("/api/v1/internal/jabber/" + route, json=data)
                if route == "inbound":
                    if result.status_code in (403, 422):
                        return
                    if result.status_code == 200:
                        receipt = result.json()
                        if receipt["status"] == "accepted":
                            return receipt.get("walk_in_error")
                        if receipt["status"] == "duplicate":
                            return
                elif result.status_code == 204:
                    return
                if result.status_code < 500 and result.status_code not in (408, 429):
                    raise RuntimeError("Refresh Jabber configuration")
            except httpx.TransportError:
                pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def existing_dm(self, peer, message_id):
        # Read only the peer's recent archive. Never feed these stanzas to
        # delivery or advance the account-wide ingestion cursor.
        iq = await self.xmpp["xep_0313"].retrieve(
            with_jid=JID(peer), rsm={"before": "", "max": 50}, timeout=10)
        fin = iq.xml.find(MAM + "fin")
        if (iq.xml.get("from") not in (None, self.account) or fin is None
                or fin.get("stable") in ("false", "0")):
            return False
        results = iq["mam"]["results"]
        if not results or len(results) > 50:
            return False
        seen = set()
        matched = False
        for envelope in results:
            result = envelope.xml.find(MAM + "result")
            if (envelope.xml.get("from") not in (None, self.account) or result is None
                    or not result.get("id") or result.get("id") in seen):
                return False
            uid = result.get("id")
            seen.add(uid)
            forwarded = result.find("{urn:xmpp:forward:0}forwarded")
            messages = forwarded.findall(CLIENT + "message") if forwarded is not None else []
            if len(messages) != 1:
                return False
            original = messages[0]
            item = self.parse(original, forwarded, uid, evidence_only=True)
            if not item or item["sender"] != peer:
                continue
            if message_id is None or item["message_id"] == message_id:
                matched = True
            # Live messages without a service stanza ID use the client ID.
            elif not any(node.get("by") == self.account and node.get("id")
                         for node in original.findall(SID + "stanza-id")):
                origin = original.find(SID + "origin-id")
                client_id = (origin.get("id") if origin is not None else None) or original.get("id")
                if client_id:
                    identity = [self.account, peer, ["client", client_id]]
                    if hashlib.sha256(json.dumps(identity).encode()).hexdigest() == message_id:
                        matched = True
        return matched and fin.findtext(RSM + "set/" + RSM + "last") == uid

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
                    await self.deliver(item)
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
                await self.deliver(item)
                if asyncio.get_running_loop().time() >= deadline:
                    break
