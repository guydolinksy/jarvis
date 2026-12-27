"""Read-only verification of a previous private conversation."""
from urllib.parse import unquote

from skills.directory.scripts.directory import chats, mail, peer as peer_email, still_current
from web import CHAT, MEMBER, MESSAGE


async def verify_dm(worker, session, config, verified, claim):
    _, web, account = session
    channel, peer = claim["channel_id"], claim["recipient"]
    address, message = mail(claim["email"]), claim["message_id"]
    if ("text" in claim or (channel is not None and not CHAT.fullmatch(channel)) or not MEMBER.fullmatch(peer)
            or peer == web.owner or address == account[0]
            or (message is not None and not MESSAGE.fullmatch(message))):
        return "unknown", None
    legacy = channel is None
    if verified.get(peer) != address or await peer_email(web, peer) != address:
        return "unknown", None
    lookup = peer if legacy else None
    roster = await chats(web, checking=channel, lookup_peer=lookup)
    expected = ("D", sorted([web.owner, peer]))
    if legacy:
        matches = [key for key, chat in roster.items() if chat[:2] == expected]
        if len(matches) > 1:
            return "unknown", None
        channel = matches[0] if matches else None
    if channel not in roster:
        status = "chat_not_found"
    else:
        if roster[channel][:2] != expected:
            return "unknown", None
        if message is not None:
            # Read evidence only. Never feed this page into inbound processing.
            rows = await web.history(channel, max(0, int(message) - 1))
            item = next((row for row in rows if str(row["id"]) == message), None)
            if (not item or item.get("properties", {}).get("deletetime")
                    or unquote(item["from"].rsplit("/", 1)[-1]).lower() != peer):
                return "unknown", None
        current = await chats(web, checking=channel, lookup_peer=lookup)
        if [key for key, chat in current.items() if chat[:2] == expected] != [channel]:
            return "unknown", None
        status = "success"
    if not await still_current(worker, session, config):
        return "unknown", None
    return status, channel if legacy and status == "success" else None
