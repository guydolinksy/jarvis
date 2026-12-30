"""Teams Web organizational chat transport. No redirects or user-controlled origins."""
import re
import secrets
from urllib.parse import quote, unquote, urlsplit

from auth import CHATS, ROSTER, USERS, WEB, InteractionRequired, Session

MEMBER = re.compile(r"8:orgid:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
CHAT = re.compile(r"19:[A-Za-z0-9_.:+%=-]+@(?:thread\.v2|unq\.gbl\.spaces)")
MESSAGE = re.compile(r"[0-9]{1,32}")


def validate_region(value):
    if value not in ("emea", "amer", "apac"):
        raise ValueError("Invalid Teams Web region")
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
        for start in range(0, len(values), 50):
            batch = values[start:start + 50]
            response = await self.request(USERS, self.profile, json=batch, params=dict(
                isMailAddress=by_email, canBeSmtpAddress=by_email, enableGuest=False,
                skypeTeamsInfo=True, includeDisabledAccounts=False, includeIBBarredUsers=False))
            yield batch, response.json()["value"]

    async def roster_data(self):
        reply = await self.request(ROSTER, self.roster, params=dict(
            isPrefetch=False, enableMembershipSummary=False, supportsSliceItems=False))
        return reply.json()

    async def create_direct(self, native):
        reply = await self.request(CHATS, self.service + "threads", json=dict(
            members=[dict(id=self.owner, role="Admin"), dict(id=native, role="User")],
            properties=dict(threadType="chat", fixedRoster=True, uniquerosterthread=True,
                            chatFilesIndexId=2)))
        key = unquote(urlsplit(reply.headers["location"]).path.rsplit("/", 1)[-1])
        if not CHAT.fullmatch(key):
            raise ValueError
        return key

    async def send(self, channel, text, *, rich_text=False):
        reply = await self.request(CHATS, self.messages(channel), json=dict(
            messagetype="RichText/Html" if rich_text else "Text", contenttype="text", content=text,
            clientmessageid=str(secrets.randbelow(9 * 10**18) + 10**18), properties={}))
        message_id = urlsplit(reply.headers["location"]).path.rsplit("/", 1)[-1]
        if not MESSAGE.fullmatch(message_id):
            raise ValueError
        return message_id

    async def history_pages(self, channel, floor):
        initial = self.messages(channel)
        url = initial
        seen = set()
        while url:
            if url in seen or len(seen) >= 50 or url.partition("?")[0] != initial:
                raise ValueError
            seen.add(url)
            opts = dict(params=dict(view="msnp24Equivalent|supportsMessageProperties",
                                    pageSize=200, startTime=floor)) if url == initial else {}
            response = await self.request(CHATS, url, **opts)
            body = response.json()
            yield response.status_code, body
            url = body.get("_metadata", {}).get("backwardLink")

    async def history(self, channel, floor):
        rows = {}
        async for _, body in self.history_pages(channel, floor):
            for item in body["messages"]:
                key = str(item["id"])
                if not MESSAGE.fullmatch(key) or item.get("conversationid", channel) != channel:
                    raise ValueError
                rows.setdefault(int(key), item)
            if not body["messages"] or min(rows) <= floor:
                break
        return [rows[k] for k in sorted(rows)]
