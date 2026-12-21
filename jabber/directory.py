"""Resolve LDAP directory mail through a trusted XEP-0055 search service."""
import asyncio
import re
from collections import Counter
from xml.etree import ElementTree as ET

from jarvis_common.codec import normalize_email
from slixmpp import JID
from slixmpp.jid import InvalidJID

SEARCH = "{jabber:iq:search}"


def mail(value):
    value = normalize_email(value)
    if not re.fullmatch(r"[^@\s*\x00-\x1f\x7f]+@[^@\s*\x00-\x1f\x7f]+", value):
        return None
    return value


class NoDirectoryMatch(Exception):
    """An authoritative legacy search returned an empty result set."""


async def search(xmpp, config, field, value, *, report_empty=False):
    service = config["search_jid"]
    if not service or not value or config["xmpp_transport"] == "plaintext":
        return None
    iq = xmpp.make_iq_set(ito=service)
    query = ET.SubElement(iq.xml, SEARCH + "query")
    ET.SubElement(query, SEARCH + field).text = value
    reply = await iq.send(timeout=8)
    queries = reply.xml.findall(SEARCH + "query")
    if reply.xml.get("from") != service or len(queries) != 1:
        raise ValueError()
    # Only accept complete, single-row legacy results. Never pick a first match.
    rows = list(queries[0])
    if report_empty and not rows and not (queries[0].text or "").strip():
        raise NoDirectoryMatch()
    if len(rows) != 1 or rows[0].tag != SEARCH + "item":
        return None
    fields = rows[0].findall(SEARCH + "email")
    email = mail(fields[0].text) if len(fields) == 1 else None
    if not email:
        return None
    try:
        jid = JID(rows[0].attrib["jid"])
        account = JID(config["jid"])
        if (not jid.user or jid.resource or jid.domain != account.domain
                or jid.bare == account.bare or jid.domain in config["muc_domains"]):
            return None
        return jid.bare, email
    except (InvalidJID, KeyError):
        return None


async def lookup(xmpp, config, email, *, report_empty=False):
    row = await search(xmpp, config, "email", email, report_empty=report_empty)
    return row[0] if row and row[1] == email else None


async def discover(xmpp, config, sender):
    # The localpart is a search key only. Require both directions to agree.
    local = JID(sender).user
    if not local or "*" in local:
        return None
    row = await search(xmpp, config, "nick", local)
    if not row or row[0] != sender:
        return None
    email = row[1]
    # A known email excluded by snapshot validation cannot become a walk-in.
    if any(mail(person["email"]) == email for person in config["directory"]):
        return None
    if await lookup(xmpp, config, email) == sender:
        return email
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
