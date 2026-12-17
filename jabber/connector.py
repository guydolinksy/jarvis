"""Direct Jabber chats, one sequential worker per linked XMPP thread."""
import asyncio
import hashlib
import json
import logging
import ssl
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
import slixmpp
from cryptography.fernet import Fernet
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

PREFIX = "4a414242-4552-"
RANGE = {"$gte": PREFIX, "$lt": "4a414242-4553-"}
FIELDS = {k: 1 for k in ("messageId", "conversationId", "parentMessageId",
                          "isCreatedByUser", "isUserSubmitted", "unfinished", "error")}
FAILURE = "Cannot safely continue this chat. Check the web conversation before retrying."


class Refused(Exception):
    pass


def digest(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def require(value):
    if not value:
        raise Refused()


class Bridge(slixmpp.ClientXMPP):
    def __init__(self, cfg, http, state, messages):
        super().__init__(cfg["jid"], cfg["password"])
        self.ssl_context = ssl.create_default_context()
        self.enable_plaintext = False
        self.enable_starttls = True
        self.enable_direct_tls = False
        self.cfg, self.http, self.db, self.messages = cfg, http, state, messages
        self.keys = Fernet(cfg["encryption_key"])
        self.url = cfg["librechat"].rstrip("/")
        origin = urlsplit(self.url)
        require(origin.scheme == "https" and origin.hostname and not origin.username
                and not origin.query and not origin.fragment and not origin.path)
        self.api = self.url + "/api/agents/v1/responses"
        self.workers = {}
        self.online = asyncio.Event()
        self.incoming = asyncio.Lock()
        self.add_event_handler("session_start", self.start_session)
        self.add_event_handler("message", self.receive)
        self.add_event_handler("disconnected", lambda _: self.online.clear())

    async def start_session(self, _):
        self.send_presence()
        self.online.set()
        async for job in self.db.jobs.find({"done": False}, {"route": 1}):
            self.wake(job["route"])

    def reply(self, job, body):
        msg = self.make_message(job["jid"], mbody=body, mtype="chat")
        if job["thread"]:
            msg["thread"] = job["thread"]
        msg.send()

    async def receive(self, msg):
        jid = msg["from"].bare
        if msg["type"] != "chat" or not msg["body"] or jid not in self.cfg["links"]:
            return
        link = self.cfg["links"][jid]
        thread = str(msg["thread"] or "")
        route = digest(self.url, self.boundjid.bare, jid, thread, link["user"], link["agent"])
        origin = msg.xml.find("{urn:xmpp:sid:0}origin-id")
        mid = origin.get("id") if origin is not None else msg.xml.get("id")
        job = dict(jid=jid, thread=thread, route=route, done=False)
        if not mid or len(mid) > 512 or len(thread) > 512 or len(msg["body"]) > 32000:
            self.reply(job, "Please send a shorter message with a stable message ID.")
            return
        owner = hashlib.sha256(link["user"].encode()).hexdigest()
        key = f"jabber-{owner}-" + digest(route, mid)
        async with self.incoming:
            try:
                job.update(body=self.keys.encrypt(msg["body"].encode()), created=time.time_ns())
                await self.db.jobs.update_one({"_id": key}, {"$setOnInsert": job}, upsert=True)
                self.wake(route)
            except PyMongoError:
                self.reply(job, "Unable to queue your message. Check the web chat before retrying.")

    def wake(self, route):
        if route not in self.workers:
            self.workers[route] = asyncio.create_task(self.drain(route))

    async def drain(self, route):
        try:
            while True:
                await self.online.wait()
                try:
                    async with self.incoming:
                        job = await self.db.jobs.find_one({"route": route, "done": False},
                                                          sort=[("created", 1)])
                        if not job:
                            return
                    link = self.cfg["links"].get(job["jid"])
                    if not link or route != digest(self.url, self.boundjid.bare, job["jid"],
                                                   job["thread"], link["user"], link["agent"]):
                        return  # revoked or rebound account, never redirect pending work
                    try:
                        answer = await self.run_job(job, link)
                    except Refused:
                        answer = FAILURE
                    await self.online.wait()
                    self.reply(job, answer)
                    await self.db.jobs.update_one({"_id": job["_id"]},
                        {"$set": {"done": True}, "$unset": {"body": ""}})
                except (PyMongoError, httpx.TransportError):
                    await asyncio.sleep(5)
                except Exception as exc:
                    print("Jabber worker suspended:", type(exc).__name__, flush=True)
                    await asyncio.sleep(30)
        finally:
            self.workers.pop(route, None)

    async def guard(self):
        indexes = await self.messages.index_information()
        idx = indexes.get("jarvis_linear", {})
        require(idx.get("unique") and idx.get("key") == [
            ("conversationId", 1), ("parentMessageId", 1)]
            and idx.get("partialFilterExpression") == {"conversationId": RANGE})

    async def head(self, user, cid):
        require(cid.startswith(PREFIX))
        rows = self.messages.find({"user": user, "conversationId": cid}, FIELDS)
        nodes = {m["messageId"]: m async for m in rows}
        leaves = nodes.keys() - {m.get("parentMessageId") for m in nodes.values()}
        require(len(leaves) == 1)
        leaf = next(iter(leaves))
        tail = nodes[leaf]
        require(not any(tail.get(k) for k in
                        ("isCreatedByUser", "isUserSubmitted", "unfinished", "error")))
        current = leaf
        while current in nodes:
            current = nodes.pop(current).get("parentMessageId")
        require(not nodes and current in (None, "", "00000000-0000-0000-0000-000000000000"))
        return leaf

    async def request(self, method, url, link, **kwargs):
        headers = {"Authorization": "Bearer " + link["key"], **kwargs.pop("headers", {})}
        response = await self.http.request(method, url, headers=headers, **kwargs)
        if response.status_code in (408, 429) or response.status_code >= 500:
            raise httpx.TransportError("retry later")
        require(response.is_success)
        return response.json()

    async def run_job(self, job, link):
        key, route = job["_id"], job["route"]
        query = {"_id": key}
        user = link["user"]
        mapping = await self.db.threads.find_one({"_id": route})
        cid = mapping["conversation"] if mapping else None
        await self.guard()
        if "parent" not in job:
            parent = await self.head(user, cid) if cid else None
            await self.db.jobs.update_one(query, {"$set": {"parent": parent}})
            job["parent"] = parent
        rid = job.get("response")
        if not rid:
            payload = dict(model=link["agent"], input=self.keys.decrypt(job["body"]).decode(),
                           store=True, background=True)
            if job["parent"]:
                payload["previous_response_id"] = job["parent"]
            data = await self.request("POST", self.api, link, json=payload,
                                      headers={"Idempotency-Key": key})
            rid = data.get("id")
            require(isinstance(rid, str) and rid.startswith("resp_"))
            await self.db.jobs.update_one(query, {"$set": {"response": rid}})
        while True:
            data = await self.request("GET", self.api + "/" + quote(rid, safe=""), link)
            require(data.get("id") == rid)
            if data.get("status") == "completed":
                break
            require(data.get("status") in ("queued", "in_progress"))
            action = data.get("required_action") or {}
            review = action.get("review_url", "")
            if review.startswith(self.url + "/responses/") and action.get("action_id") != job.get("review"):
                await self.online.wait()
                self.reply(job, "Review this request in LibreChat: " + review)
                job["review"] = action["action_id"]
                await self.db.jobs.update_one(query, {"$set": {"review": job["review"]}})
            await asyncio.sleep(3)
        saved = await self.messages.find_one({"user": user, "messageId": rid}, FIELDS)
        require(saved and saved["conversationId"].startswith(PREFIX))
        require(not cid or cid == saved["conversationId"])
        cid = saved["conversationId"]
        await self.db.threads.update_one({"_id": route},
            {"$setOnInsert": {"conversation": cid}}, upsert=True)
        require(await self.head(user, cid) == rid)
        answer = "\n".join(part["text"] for item in data.get("output", [])
                           if item.get("type") == "message" for part in item.get("content", [])
                           if part.get("type") == "output_text" and part.get("text"))
        url = self.url + "/c/" + quote(cid, safe="")
        return (answer[:6000] + ("…" if len(answer) > 6000 else "") + "\n" + url).strip()


async def main():
    logging.disable(logging.CRITICAL)
    cfg = json.loads(Path("/etc/jabber/config.json").read_text())
    async with (AsyncMongoClient(cfg["state_uri"], w="majority") as state,
                AsyncMongoClient(cfg["history_uri"]) as history,
                httpx.AsyncClient(timeout=40, trust_env=False) as http):
        bridge = Bridge(cfg, http, state.get_default_database(),
                        history.get_default_database().messages)
        await bridge.guard()
        await bridge.db.jobs.create_index([("route", 1), ("done", 1), ("created", 1)])
        bridge.connect(cfg["host"], cfg.get("port", 5222))
        await bridge.disconnected


if __name__ == "__main__":
    asyncio.run(main())
