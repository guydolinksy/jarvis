"""Single-writer Mattermost direct-message bridge."""
import hashlib
import json
import os
import re
import sqlite3
import time
from urllib.parse import quote, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http = build_opener(NoRedirect)


def origin(name):
    value = os.environ[name].rstrip("/")
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
        raise ValueError(name)
    return value


mm = origin("MATTERMOST_URL") + "/api/v4"
lc = origin("LIBRECHAT_URL") + "/api/agents/v1/responses"
token = os.environ["MATTERMOST_BOT_TOKEN"]
links = json.loads(os.environ["MATTERMOST_LINKS_JSON"])
if not isinstance(links, dict) or not links or not token:
    raise ValueError("Missing bot token or bindings")
for uid, entry in links.items():
    if not re.fullmatch("[a-z0-9]{26}", uid) or not all(
        isinstance(entry[k], str) and entry[k].strip() for k in ("agent_id", "api_key")
    ):
        raise ValueError("Invalid binding")
if len({v["api_key"] for v in links.values()}) != len(links):
    raise ValueError("Agent keys must be user-specific")


def call(path, body=None, key=None, idem=None):
    headers = {"Authorization": "Bearer " + (key or token), "Content-Type": "application/json"}
    if idem:
        headers["Idempotency-Key"] = idem
    request = Request((lc if key else mm) + path,
                      None if body is None else json.dumps(body).encode(), headers)
    with http.open(request, timeout=25) as response:
        return json.load(response)


os.umask(0o077)
db = sqlite3.connect("/data/mattermost.db", isolation_level=None)
db.executescript("""
CREATE TABLE IF NOT EXISTS sources(scope TEXT PRIMARY KEY, since INTEGER);
CREATE TABLE IF NOT EXISTS jobs(scope TEXT, post TEXT, root TEXT, response TEXT,
    done INTEGER DEFAULT 0, notified INTEGER DEFAULT 0, PRIMARY KEY(scope,post));
CREATE INDEX IF NOT EXISTS pending ON jobs(scope,done);
CREATE TABLE IF NOT EXISTS heads(scope TEXT, root TEXT, response TEXT, PRIMARY KEY(scope,root));
""")


def discover(scope, channel, user):
    db.execute("INSERT OR IGNORE INTO sources VALUES (?,?)", (scope, time.time_ns() // 1000000))
    since, = db.execute("SELECT since FROM sources WHERE scope=?", (scope,)).fetchone()
    before = ""
    posts = []
    while True:
        page = call(f"/channels/{channel}/posts?per_page=100" + before)
        ids = page["order"]
        posts.extend(page["posts"][i] for i in ids)
        if len(ids) < 100 or posts[-1]["create_at"] < since:
            break
        before = "&before=" + ids[-1]
    for p in reversed(posts):
        if p["create_at"] < since or p["user_id"] != user or p["channel_id"] != channel:
            continue
        if p.get("type") or p.get("delete_at") or not p["message"].strip():
            continue
        db.execute("INSERT OR IGNORE INTO jobs(scope,post,root) VALUES (?,?,?)",
                   (scope, p["id"], p["root_id"] or p["id"]))
    if posts:
        db.execute("UPDATE sources SET since=max(since,?) WHERE scope=?",
                   (max(p["create_at"] for p in posts) - 10000, scope))


def deliver(bot, channel, root, marker, message):
    thread = call(f"/posts/{root}/thread")
    if any(p["user_id"] == bot and p.get("props", {}).get("jarvis_reply") == marker
           for p in thread["posts"].values()):
        return
    call("/posts", {"channel_id": channel, "root_id": root, "message": message,
                    "props": {"jarvis_reply": marker}})


def process(bot, user, channel, scope, link, job):
    post, root, response, notified = job
    key = link["api_key"]
    if not response:
        p = call("/posts/" + post)
        if (p["user_id"] != user or p["channel_id"] != channel or p.get("delete_at")
                or (p["root_id"] or p["id"]) != root or not p["message"].strip()):
            db.execute("UPDATE jobs SET done=1 WHERE scope=? AND post=?", (scope, post))
            return
        body = dict(model=link["agent_id"], input=p["message"], background=True, store=True)
        head = db.execute("SELECT response FROM heads WHERE scope=? AND root=?", (scope, root)).fetchone()
        if head:
            body["previous_response_id"] = head[0]
        response = call("", body, key, "mattermost-" + scope + "-" + post)["id"]
        db.execute("UPDATE jobs SET response=? WHERE scope=? AND post=?", (response, scope, post))
        return
    result = call("/" + quote(response, safe=""), key=key)
    status = result["status"]
    if status in ("failed", "cancelled", "incomplete", "expired"):
        message = "The agent could not complete this request. Please start a new message."
    elif status == "completed":
        message = "\n".join(c["text"] for item in result.get("output", [])
                            if item.get("type") == "message" and item.get("role") == "assistant"
                            for c in item.get("content", []) if c.get("type") == "output_text")
        message = message.strip() or "The agent returned no text."
    else:
        if status == "requires_action" and not notified:
            deliver(bot, channel, root, post + "-review", "Please review the pending action in LibreChat.")
            db.execute("UPDATE jobs SET notified=1 WHERE scope=? AND post=?", (scope, post))
        return
    for i in range(0, len(message), 3500):
        deliver(bot, channel, root, f"{post}-{i}", message[i:i+3500])
    db.execute("BEGIN")
    try:
        if status == "completed":
            db.execute("INSERT OR REPLACE INTO heads VALUES (?,?,?)", (scope, root, response))
        db.execute("UPDATE jobs SET done=1 WHERE scope=? AND post=?", (scope, post))
        db.commit()
    except Exception:
        db.rollback()
        raise


def report(error):
    print("Mattermost worker retry:", type(error).__name__, getattr(error, "code", ""))


def run():
    bot = call("/users/me")["id"]
    channels = {}
    while True:
        for user, link in links.items():
            try:
                if user not in channels:
                    direct = call("/channels/direct", [bot, user])
                    if direct["type"] != "D" or set(direct["name"].split("__")) != {bot, user}:
                        raise ValueError("Unexpected DM participants")
                    channels[user] = direct["id"]
                channel = channels[user]
                scope = hashlib.sha256(json.dumps([mm, lc, bot, user, channel, link["agent_id"],
                                                   link["api_key"]]).encode()).hexdigest()
                discover(scope, channel, user)
                jobs = db.execute("""SELECT post,root,response,notified FROM jobs WHERE rowid IN
                    (SELECT min(rowid) FROM jobs WHERE scope=? AND done=0 GROUP BY root)""",
                                  (scope,)).fetchall()
                for job in jobs:
                    try:
                        process(bot, user, channel, scope, link, job)
                    except Exception as error:
                        report(error)
            except Exception as error:
                report(error)
        time.sleep(5)


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        report(error)
        raise SystemExit(1) from None
