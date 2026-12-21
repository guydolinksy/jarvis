"""Resolve verified directory mail through a trusted XEP-0055 search service."""
import asyncio
import os
import re
from collections import Counter
from xml.etree import ElementTree as ET

from slixmpp import JID
from slixmpp.jid import InvalidJID

SEARCH = "{jabber:iq:search}"
SERVICE = os.getenv("JABBER_SEARCH_JID", "")


def mail(value):
    if not isinstance(value, str) or not re.fullmatch(r"[^@\s*]+@[^@\s*]+", value):
        return None
    return value.casefold()


async def lookup(xmpp, config, email):
    if not SERVICE or not email or config["xmpp_transport"] == "plaintext":
        return None
    service = JID(SERVICE)
    if service.user or service.resource or service.domain != SERVICE:
        raise ValueError()
    iq = xmpp.make_iq_set(ito=SERVICE)
    query = ET.SubElement(iq.xml, SEARCH + "query")
    ET.SubElement(query, SEARCH + "email").text = email
    reply = await iq.send(timeout=8)
    queries = reply.xml.findall(SEARCH + "query")
    if reply.xml.get("from") != SERVICE or len(queries) != 1:
        raise ValueError()
    # Only accept complete, single-row legacy results. Never pick a first match.
    rows = list(queries[0])
    if len(rows) != 1 or rows[0].tag != SEARCH + "item":
        return None
    fields = rows[0].findall(SEARCH + "email")
    if len(fields) != 1 or mail(fields[0].text) != email:
        return None
    try:
        jid = JID(rows[0].attrib["jid"])
        account = JID(config["jid"])
        if (not jid.user or jid.resource or jid.domain != account.domain
                or jid.bare == account.bare or jid.domain in config["muc_domains"]):
            return None
        return jid.bare
    except (InvalidJID, KeyError):
        return None


async def resolve(xmpp, config):
    people = [(p["uid"], mail(p["email"])) for p in config["directory"]]
    emails = Counter(email for _, email in people)
    users = Counter(uid for uid, _ in people)
    matches = {}
    for start in range(0, len(people), 8):
        batch = people[start:start + 8]
        addresses = await asyncio.gather(*(lookup(xmpp, config, email) for _, email in batch))
        for (uid, email), address in zip(batch, addresses):
            if address:
                matches.setdefault(address, []).append((uid, email))
    return {address: rows[0] for address, rows in matches.items()
            if len(rows) == 1 and users[rows[0][0]] == emails[rows[0][1]] == 1}
