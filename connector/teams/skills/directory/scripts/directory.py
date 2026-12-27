"""Validate account, directory and roster evidence for this configuration."""
import re
from collections import Counter, defaultdict

from jarvis_common.codec import normalize_email

from backend import post, scoped, settings
from web import CHAT, MEMBER, validate_region


def mail(value):
    value = normalize_email(value)
    if not re.fullmatch(r"[^@\s/\\\x00-\x1f\x7f]+@[^@\s/\\\x00-\x1f\x7f]+", value):
        raise ValueError
    return value


def identity(config):
    if (config["instance"] != "teams"
            or not config["revision"] or not config["credential_id"] or "password" in config
            or mail(config["username"]) != config["username"]):
        raise ValueError
    return config["username"], config["credential_id"], validate_region(config.get("region", "emea"))


async def profiles(web, values, by_email):
    result = defaultdict(list)
    async for batch, rows in web.profiles(values, by_email):
        for row in rows:
            native = row["mri"].lower()
            if (not MEMBER.fullmatch(native) or row.get("userType", "").lower() == "guest"
                    or not row.get("email")):
                continue
            email = mail(row["email"])
            key = email if by_email else native
            if key in batch:
                result[key].append(native if by_email else email)
    return {k: v[0] for k, v in result.items() if len(v) == 1}


async def resolve(web, emails):
    forward = await profiles(web, emails, True)
    counts = Counter(forward.values())
    reverse = await profiles(web, list(counts), False)
    return {email: native for email, native in forward.items()
            if counts[native] == 1 and reverse.get(native) == email}


async def peer(web, native):
    email = (await profiles(web, [native], False))[native]
    if (await resolve(web, [email])).get(email) != native:
        raise ValueError
    return email


async def chats(web, *, checking=None, lookup_peer=None):
    body = await web.roster_data()
    if (body["metadata"].get("isPartialData") is not False
            or body["metadata"].get("hasMoreChats") is not False
            or body["metadata"].get("isPartialResponse")
            or body.get("conversationFolders", {}).get("isPartialResponse")
            or not isinstance(body["chats"], list)):
        raise ValueError
    result = {}
    seen = set()
    for chat in body["chats"]:
        key = chat["id"]
        if not CHAT.fullmatch(key):
            continue
        if key in seen:
            raise ValueError
        seen.add(key)
        if (not isinstance(chat.get("members"), list)
                or any(not isinstance(m.get("mri"), str) for m in chat["members"])):
            continue
        members = [m["mri"].lower() for m in chat["members"]]
        if ((chat.get("tenantId") or "").lower() != web.tenant
                or (chat.get("threadType") or "").lower() != "chat"
                or any(chat.get(k) for k in ("isExternal", "isDisabled", "isConversationDeleted",
                                            "isMessagingDisabled", "isPartialResponse", "hasMoreMembers"))
                or any(m.get("isIdentityMasked") for m in chat["members"])
                or not all(MEMBER.fullmatch(m) for m in members)
                or len(set(members)) != len(members) or web.owner not in members
                or chat.get("memberCount", len(members)) != len(members)
                or not 2 <= len(members) <= 10000 or type(chat["isOneOnOne"]) is not bool
                or (chat["isOneOnOne"] and len(members) != 2)):
            continue
        result[key] = ("D" if chat["isOneOnOne"] else "group", sorted(members),
                       (chat.get("title") or key)[:512])
    # An excluded chat is not proof of absence, even in a complete roster.
    if checking in seen and checking not in result:
        raise ValueError
    if lookup_peer is not None:
        for chat in body["chats"]:
            if chat["id"] not in seen or chat["id"] in result or chat.get("isOneOnOne") is False:
                continue
            members = chat.get("members")
            if (not isinstance(members, list) or len(members) != 2
                    or chat.get("isPartialResponse") or chat.get("hasMoreMembers")
                    or any(m.get("isIdentityMasked") or not isinstance(m.get("mri"), str)
                           or not MEMBER.fullmatch(m["mri"].lower()) for m in members)
                    or lookup_peer in {m["mri"].lower() for m in members}):
                raise ValueError
    return result


async def direct(web, native):
    expected = sorted([web.owner, native])
    matches = [k for k, (kind, members, _) in (await chats(web)).items()
               if kind == "D" and members == expected]
    if len(matches) == 1:
        return matches[0]
    if matches or native == web.owner:
        raise ValueError
    return await web.create_direct(native)


async def publish(api, web, config):
    username, _, region = identity(config)
    if web.region != region:
        raise ValueError
    people = {mail(p["email"]): p["uid"] for p in config["directory"]}
    if len(people) != len(config["directory"]) or len(set(people.values())) != len(people):
        raise ValueError
    matches = await resolve(web, list(people.keys() | {username}))
    if matches.pop(username, None) != web.owner:
        raise ValueError
    latest = await post(api, "identities", dict(
        revision=config["revision"], instance="teams", account=username,
        identities=[dict(uid=people[address], member_id=native) for address, native in matches.items()]))
    if identity(scoped(api, latest)) != identity(config) or latest["directory"] != config["directory"]:
        raise ValueError
    return latest, {native: address for address, native in matches.items()}


async def still_current(worker, session, config):
    api, _, account = session
    latest = await settings(api)
    return (worker.registered() and worker.active is session and latest is not None
            and identity(latest) == account and latest["revision"] == config["revision"]
            and latest["directory"] == config["directory"])
