"""Local XMPP transport, directory queries and single-stanza delivery."""
import asyncio
import ipaddress
import socket
from contextlib import suppress
from typing import NamedTuple
from uuid import uuid4
from xml.etree import ElementTree as ET

from slixmpp import ClientXMPP, JID

CLIENT = "{jabber:client}"
MAM = "{urn:xmpp:mam:2}"
SID = "{urn:xmpp:sid:0}"
DELAY = "{urn:xmpp:delay}delay"
RECEIPTS = "{urn:xmpp:receipts}"
STANZAS = "{urn:ietf:params:xml:ns:xmpp-stanzas}"
RSM = "{http://jabber.org/protocol/rsm}"
XHTML = "{http://www.w3.org/1999/xhtml}"
SEARCH = "{jabber:iq:search}"


def bare(value):
    if not isinstance(value, str) or "/" in value or value.strip() != value:
        raise ValueError()
    jid = JID(value)
    if not jid.user or not jid.domain or jid.resource:
        raise ValueError()
    return jid.bare


async def socket_host(host, port):
    if ("." not in host or not host.rsplit(".", 1)[1].isalpha()
            or host.lower().endswith((".localhost", ".localdomain", ".docker.internal"))
            or host.lower() in ("metadata.google.internal", "metadata.azure.internal")):
        raise ValueError()
    # Resolve once per session. Reject mixed answers and pass only a numeric
    # endpoint to the transport, leaving the XMPP service identity unchanged.
    answers = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = []
    for family, _, _, _, endpoint in answers:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise ValueError()
        address = ipaddress.ip_address(endpoint[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if (address.is_loopback or address.is_link_local or address.is_multicast
                or address.is_unspecified or address.is_reserved
                or str(address) in ("168.63.129.16", "100.100.100.200", "fd00:ec2::254")
                or (address.version == 4 and address.packed[0] == 0)):
            raise ValueError()
        addresses.append(str(address))
    if not addresses:
        raise ValueError()
    return addresses[0]


def session_matches(xmpp, sender, mode):
    if not xmpp.transport or xmpp.boundjid.bare != sender:
        return False
    encrypted = xmpp.transport.get_extra_info("ssl_object") is not None
    return encrypted == (mode != "plaintext")


async def connect(sender, password, host, port, mode, tls):
    plaintext = mode == "plaintext"
    xmpp = ClientXMPP(sender, password, plugin_config={
        "feature_mechanisms": {
            "unencrypted_scram": plaintext, "unencrypted_plain": plaintext,
            "unencrypted_digest": plaintext, "unencrypted_cram": plaintext,
        }
    })
    if not plaintext:
        xmpp.ssl_context = tls
    xmpp.auto_authorize = False
    xmpp.auto_subscribe = False
    xmpp.enable_plaintext = plaintext
    xmpp.enable_direct_tls = mode == "direct_tls"
    xmpp.enable_starttls = mode == "starttls"
    ready = asyncio.get_running_loop().create_future()

    stopped = asyncio.Event()
    xmpp.register_plugin("xep_0313")

    def finish(success):
        if not success:
            stopped.set()
        if not ready.done():
            ready.set_result(success)

    xmpp.add_event_handler("session_start", lambda _: finish(True))
    for event in ("failed_auth", "connection_failed", "disconnected"):
        xmpp.add_event_handler(event, lambda _: finish(False))
    try:
        async with asyncio.timeout(30):
            endpoint = await socket_host(host, port)
            xmpp.connect(endpoint, port)
            if not await ready or stopped.is_set() or not session_matches(xmpp, sender, mode):
                raise ConnectionError()
        return xmpp, stopped
    except BaseException:
        await disconnect(xmpp)
        raise


async def disconnect(xmpp):
    xmpp.cancel_connection_attempt()
    if xmpp.transport:
        with suppress(Exception):
            await asyncio.wait_for(xmpp.disconnect(wait=2), timeout=3)
        if xmpp.transport:
            xmpp.abort()


async def search_rows(xmpp, service, field, value):
    iq = xmpp.make_iq_set(ito=service)
    query = ET.SubElement(iq.xml, SEARCH + "query")
    ET.SubElement(query, SEARCH + field).text = value
    reply = await iq.send(timeout=8)
    queries = reply.xml.findall(SEARCH + "query")
    if reply.xml.get("from") != service or len(queries) != 1:
        raise ValueError()
    return queries[0]


def chat(xmpp, peer, body, thread=None, rich=None):
    message = xmpp.make_message(mto=peer, mbody=body, mtype="chat")
    if thread:
        message["thread"] = thread
    if rich is not None:
        message.xml.append(rich)
    return message


class Receipts:
    def __init__(self, xmpp, account):
        self.xmpp = xmpp
        self.account = account
        self.domain = JID(account).domain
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


class ArchivePage(NamedTuple):
    entries: list[tuple[str, ET.Element, ET.Element]]
    last: str
    complete: bool


async def archive(xmpp, account, *, peer=None, start=None, cursor=None):
    """Read one stable MAM page, validating envelopes before exposing any entries."""
    if peer is not None:
        iq = await xmpp["xep_0313"].retrieve(
            with_jid=JID(peer), rsm={"before": "", "max": 50}, timeout=10)
        if iq.xml.get("from") not in (None, account):
            return None
    else:
        paging = {"max": 50}
        if cursor:
            paging["after"] = cursor
        iq = await xmpp["xep_0313"].retrieve(start=start, rsm=paging, timeout=30)
    fin = iq.xml.find(MAM + "fin")
    if fin is None or fin.get("stable") in ("false", "0"):
        return None
    results = iq["mam"]["results"]
    if not results or len(results) > 50:
        return None
    entries = []
    seen = set()
    for envelope in results:
        source = envelope.xml.get("from")
        if source not in (None, account) and (peer is not None or source):
            return None
        result = envelope.xml.find(MAM + "result")
        uid = result.get("id") if result is not None else None
        if not uid or uid in seen:
            return None
        seen.add(uid)
        forwarded = result.find("{urn:xmpp:forward:0}forwarded")
        messages = forwarded.findall(CLIENT + "message") if forwarded is not None else []
        if not messages or (peer is not None and len(messages) != 1):
            return None
        entries.append((uid, messages[0], forwarded))
    last = fin.findtext(RSM + "set/" + RSM + "last")
    if last != entries[-1][0]:
        return None
    return ArchivePage(entries, last, fin.get("complete") in ("true", "1"))


def xhtml(paragraphs):
    """Encode text/link runs as XHTML-IM only when a link is present."""
    if not any(url for paragraph in paragraphs for _, url in paragraph):
        return None
    html = ET.Element("{http://jabber.org/protocol/xhtml-im}html")
    body = ET.SubElement(html, XHTML + "body")
    for paragraph in paragraphs:
        node = ET.SubElement(body, XHTML + "p")
        for text, url in paragraph:
            if url:
                ET.SubElement(node, XHTML + "a", href=url).text = text
                continue
            for index, line in enumerate(text.splitlines()):
                if index:
                    ET.SubElement(node, XHTML + "br")
                if len(node):
                    node[-1].tail = (node[-1].tail or "") + line
                else:
                    node.text = (node.text or "") + line
    return html


async def destination_page(xmpp, account, channel, room, start, cursor):
    """Read an independent XEP-0313 result set without moving the ingestion cursor."""
    paging = {"max": 1, "before": ""} if start is None else {"max": 50}
    if cursor:
        paging["after"] = cursor
    target = {"jid": JID(channel)} if room else {"with_jid": JID(channel)}
    iq = await xmpp["xep_0313"].retrieve(start=start, rsm=paging, timeout=8, **target)
    sources = (channel,) if room else (None, account)
    if iq.xml.get("from") not in sources or iq.xml.get("type") != "result":
        raise ValueError()
    fin, = iq.xml.findall(MAM + "fin")
    if (fin.get("stable", "true") not in ("true", "1")
            or fin.get("complete", "false") not in ("true", "1", "false", "0")):
        raise ValueError()
    rsm, = fin.findall(RSM + "set")
    count, = rsm.findall(RSM + "count")
    if not count.text or not count.text.isascii() or not count.text.isdecimal():
        raise ValueError()
    entries = []
    for envelope in iq["mam"]["results"]:
        if envelope.xml.get("from") not in sources:
            raise ValueError()
        result, = envelope.xml.findall(MAM + "result")
        forwarded, = result.findall("{urn:xmpp:forward:0}forwarded")
        message, = forwarded.findall(CLIENT + "message")
        delay, = forwarded.findall(DELAY)
        entries.append((result.attrib["id"], message, delay.attrib["stamp"]))
    if len(entries) > paging["max"]:
        raise ValueError()
    if entries:
        first, = rsm.findall(RSM + "first")
        last, = rsm.findall(RSM + "last")
        if first.text != entries[0][0] or last.text != entries[-1][0]:
            raise ValueError()
    elif rsm.find(RSM + "first") is not None or rsm.find(RSM + "last") is not None:
        raise ValueError()
    return entries, int(count.text), fin.get("complete") in ("true", "1")
