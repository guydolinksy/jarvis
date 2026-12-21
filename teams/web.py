"""Teams Web organizational chat transport. No redirects or user-controlled origins."""
import re
import secrets
from collections import Counter, defaultdict
from urllib.parse import quote, unquote, urlsplit

from jarvis_common.codec import normalize_email

from auth import CHATS, ROSTER, USERS, WEB, InteractionRequired, Session

MEMBER = re.compile(r"8:orgid:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
CHAT = re.compile(r"19:[A-Za-z0-9_.:+%=-]+@(?:thread\.v2|unq\.gbl\.spaces)")
MESSAGE = re.compile(r"[0-9]{1,32}")


def validate_region(value):
    if value not in ("emea", "amer", "apac"):
        raise ValueError("Invalid Teams Web region")
    return value


def mail(value):
    value = normalize_email(value)
    if not re.fullmatch(r"[^@\s/\\\x00-\x1f\x7f]+@[^@\s/\\\x00-\x1f\x7f]+", value):
        raise ValueError
    return value


class Teams(Session):
    def __init__(self, http, region):
        super().__init__(http)
        self.region = validate_region(region)
        self.service = WEB + f"/api/chatsvc/{self.region}/v1/"
        self.profile = WEB + f"/api/mt/{self.region}/beta/users/fetchShortProfile"
        self.roster = WEB + f"/api/csa/{self.region}/api/v3/teams/users/me"

    def messages(self, channel):
        if not CHAT.fullmatch(channel):
            raise ValueError
        return self.service + "users/ME/conversations/" + quote(channel, safe="") + "/messages"

    async def request(self, resource, url, **kwargs):
        token = await self.token(resource)
        response = await self.http.request("POST" if "json" in kwargs else "GET", url,
                                           headers={"Authorization": "Bearer " + token}, **kwargs)
        if response.status_code == 401:
            self.blocked = True
            raise InteractionRequired
        return response.raise_for_status()

    async def profiles(self, values, by_email):
        result = defaultdict(list)
        for start in range(0, len(values), 50):
            batch = values[start:start + 50]
            response = await self.request(USERS, self.profile, json=batch, params=dict(
                isMailAddress=by_email, canBeSmtpAddress=by_email, enableGuest=False,
                skypeTeamsInfo=True, includeDisabledAccounts=False, includeIBBarredUsers=False))
            for row in response.json()["value"]:
                native = row["mri"].lower()
                if (not MEMBER.fullmatch(native) or row.get("userType", "").lower() == "guest"
                        or not row.get("email")):
                    continue
                email = mail(row["email"])
                key = email if by_email else native
                if key in batch:
                    result[key].append(native if by_email else email)
        return {k: v[0] for k, v in result.items() if len(v) == 1}

    async def resolve(self, emails):
        forward = await self.profiles(emails, True)
        counts = Counter(forward.values())
        reverse = await self.profiles(list(counts), False)
        return {email: native for email, native in forward.items()
                if counts[native] == 1 and reverse.get(native) == email}

    async def peer(self, native):
        email = (await self.profiles([native], False))[native]
        if (await self.resolve([email])).get(email) != native:
            raise ValueError
        return email

    async def chats(self, *, checking=None, lookup_peer=None):
        reply = await self.request(ROSTER, self.roster, params=dict(
            isPrefetch=False, enableMembershipSummary=False, supportsSliceItems=False))
        body = reply.json()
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
            if ((chat.get("tenantId") or "").lower() != self.tenant
                    or (chat.get("threadType") or "").lower() != "chat"
                    or any(chat.get(k) for k in ("isExternal", "isDisabled", "isConversationDeleted",
                                                "isMessagingDisabled", "isPartialResponse", "hasMoreMembers"))
                    or any(m.get("isIdentityMasked") for m in chat["members"])
                    or not all(MEMBER.fullmatch(m) for m in members)
                    or len(set(members)) != len(members) or self.owner not in members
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

    async def direct(self, native):
        expected = sorted([self.owner, native])
        matches = [k for k, (kind, members, _) in (await self.chats()).items()
                   if kind == "D" and members == expected]
        if len(matches) == 1:
            return matches[0]
        if matches or native == self.owner:
            raise ValueError
        reply = await self.request(CHATS, self.service + "threads", json=dict(
            members=[dict(id=self.owner, role="Admin"), dict(id=native, role="User")],
            properties=dict(threadType="chat", fixedRoster=True, uniquerosterthread=True,
                            chatFilesIndexId=2)))
        key = unquote(urlsplit(reply.headers["location"]).path.rsplit("/", 1)[-1])
        if not CHAT.fullmatch(key):
            raise ValueError
        return key

    async def send(self, channel, text):
        reply = await self.request(CHATS, self.messages(channel), json=dict(
            messagetype="Text", contenttype="text", content=text,
            clientmessageid=str(secrets.randbelow(9 * 10**18) + 10**18), properties={}))
        if not MESSAGE.fullmatch(urlsplit(reply.headers["location"]).path.rsplit("/", 1)[-1]):
            raise ValueError

    async def history(self, channel, floor):
        initial = self.messages(channel)
        url = initial
        seen = set()
        rows = {}
        while url:
            if url in seen or len(seen) >= 50 or url.partition("?")[0] != initial:
                raise ValueError
            seen.add(url)
            opts = dict(params=dict(view="msnp24Equivalent|supportsMessageProperties",
                                    pageSize=200, startTime=floor)) if url == initial else {}
            body = (await self.request(CHATS, url, **opts)).json()
            for item in body["messages"]:
                key = str(item["id"])
                if not MESSAGE.fullmatch(key) or item.get("conversationid", channel) != channel:
                    raise ValueError
                rows.setdefault(int(key), item)
            url = body.get("_metadata", {}).get("backwardLink")
            if not body["messages"] or min(rows) <= floor:
                break
        return [rows[k] for k in sorted(rows)]
