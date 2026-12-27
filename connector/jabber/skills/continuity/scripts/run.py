"""Prove the existing private route from read-only archive evidence."""
import hashlib
import json
import re

from slixmpp import JID

from configuration import same_config, settings
from skills.directory.scripts.run import NoDirectoryMatch, lookup, mail
from transport import SID, archive, bare


async def existing_dm(receiver, peer, message_id):
    # Read only the peer's recent archive. Never feed these stanzas to
    # delivery or advance the account-wide ingestion cursor.
    page = await archive(receiver.xmpp, receiver.account, peer=peer)
    if not page:
        return False
    matched = False
    for uid, original, forwarded in page.entries:
        item = receiver.parse(original, forwarded, uid, evidence_only=True)
        if not item or item["sender"] != peer:
            continue
        if message_id is None or item["message_id"] == message_id:
            matched = True
        # Live messages without a service stanza ID use the client ID.
        elif not any(node.get("by") == receiver.account and node.get("id")
                     for node in original.findall(SID + "stanza-id")):
            origin = original.find(SID + "origin-id")
            client_id = (origin.get("id") if origin is not None else None) or original.get("id")
            if client_id:
                identity = [receiver.account, peer, ["client", client_id]]
                if hashlib.sha256(json.dumps(identity).encode()).hexdigest() == message_id:
                    matched = True
    return matched


async def verify_dm(receiver, reply):
    if set(reply) != {"kind", "id", "channel_id", "recipient", "email", "message_id"}:
        return "unknown"
    peer = reply["recipient"]
    email = mail(reply["email"])
    message_id = reply["message_id"]
    if (not email or reply["channel_id"] not in (None, peer) or bare(peer) != peer
            or peer == receiver.account or JID(peer).domain != receiver.domain
            or JID(peer).domain in receiver.config["muc_domains"]
            or (message_id is not None and not re.fullmatch(r"[0-9a-f]{64}", message_id))
            or any((jid == peer) != (bound_email == email)
                   for jid, (_, bound_email) in receiver.verified.items())):
        return "unknown"
    try:
        address = await lookup(receiver.xmpp, receiver.config, email, report_empty=True)
    except NoDirectoryMatch:
        status = "unreachable"
    else:
        if (address != peer or receiver.verified.get(peer, (None, None))[1] != email
                or not await existing_dm(receiver, peer, message_id)):
            return "unknown"
        status = "success"
    latest = await settings(receiver.api)
    if not receiver.can_reply() or not same_config(receiver.config, latest):
        return "unknown"
    return status
