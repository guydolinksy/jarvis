"""XEP-0045 discovery, joining and affiliation queries."""
from xml.etree import ElementTree as ET

from slixmpp import JID

MUC = "{http://jabber.org/protocol/muc}"
USER = "{http://jabber.org/protocol/muc#user}"
ADMIN = "{http://jabber.org/protocol/muc#admin}"
INFO = "{http://jabber.org/protocol/disco#info}"


def address(value):
    jid = JID(value)
    if not jid.user or len(jid.bare) > 512:
        raise ValueError()
    return jid


async def query(xmpp, room, namespace, affiliation=None):
    iq = xmpp.make_iq_get(ito=room)
    query = ET.SubElement(iq.xml, namespace + "query")
    if affiliation:
        ET.SubElement(query, ADMIN + "item", affiliation=affiliation)
    reply = await iq.send(timeout=10)
    payload = reply.xml.find(namespace + "query")
    if reply.xml.get("from") != room or payload is None:
        raise ValueError()
    return payload


def join(xmpp, room, nickname):
    presence = xmpp.make_presence(pto=room + "/" + nickname)
    ET.SubElement(ET.SubElement(presence.xml, MUC + "x"), MUC + "history", maxstanzas="0")
    presence.send()
