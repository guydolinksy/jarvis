"""Single-workspace Slack Socket Mode connector for LibreChat."""
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from cryptography.fernet import Fernet
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from slack_sdk.socket_mode import SocketModeClient
from slack_sdk.socket_mode.response import SocketModeResponse

# SDK error messages may include envelope contents and authenticated URLs.
logging.disable(logging.CRITICAL)
os.umask(0o077)
secrets = Path("/run/secrets/slack")
origin = os.environ["LIBRECHAT_URL"].rstrip("/")
url = urlsplit(origin)
if url.scheme != "https" or not url.hostname or url.username or url.path or url.query or url.fragment:
    raise SystemExit("LIBRECHAT_URL must be an HTTPS origin")
endpoint = origin + "/api/agents/v1/responses"


def secret(name):
    return (secrets / name).read_text().strip()


cipher = Fernet(secret("encryption_key").encode())
api = WebClient(token=secret("bot_token"), timeout=15, retry_handlers=[])
try:
    identity = api.auth_test()
except Exception as error:
    raise SystemExit("Slack authentication failed: " + type(error).__name__) from None
team = identity["team_id"]
http = httpx.Client(timeout=25, follow_redirects=False, trust_env=False)


def bindings():
    links = {}
    keys = set()
    principals = set()
    for item in json.loads(secret("bindings.json")):
        for field in ("team", "user", "principal", "agent", "api_key"):
            if not isinstance(item[field], str) or not item[field].strip():
                raise ValueError("Missing binding field")
        if (item["team"] != team or item["user"] in links or
                item["api_key"] in keys or item["principal"] in principals):
            raise ValueError("Unexpected workspace or duplicate account binding")
        links[item["user"]] = item
        keys.add(item["api_key"])
        principals.add(item["principal"])
    return links


def database():
    db = sqlite3.connect("/data/slack.sqlite3", timeout=1)
    db.row_factory = sqlite3.Row
    return db


def route_id(link, channel, root):
    scope = [team, link["user"], link["principal"], link["agent"], channel, root]
    return hashlib.sha256(json.dumps(scope).encode()).hexdigest()


def enqueue(client, request):
    if request.type != "events_api":
        return
    payload = request.payload
    e = payload.get("event", {})
    user = e.get("user")
    link = bindings().get(user)
    if (payload.get("team_id") == team and e.get("type") == "message"
            and e.get("channel_type") == "im" and e.get("channel", "").startswith("D")
            and not e.get("bot_id") and not e.get("subtype") and not e.get("hidden")
            and user != identity["user_id"] and link
            and e.get("text", "").strip() and not e.get("files")):
        root = e.get("thread_ts") or e["ts"]
        route = route_id(link, e["channel"], root)
        data = cipher.encrypt(json.dumps([user, e["channel"], root, e["text"]]).encode())
        with closing(database()) as db, db:
            db.execute("INSERT OR IGNORE INTO jobs(event,route,data) VALUES(?,?,?)",
                       (payload["event_id"], route, data))
    client.send_socket_mode_response(SocketModeResponse(envelope_id=request.envelope_id))


def send(channel, root, text):
    api.chat_postMessage(channel=channel, thread_ts=root, text=text,
                         mrkdwn=False, parse="none", unfurl_links=False, unfurl_media=False)


def finish(db, job, head=None):
    with db:
        if head:
            db.execute("INSERT OR REPLACE INTO heads VALUES(?,?)", (job["route"], head))
        db.execute("UPDATE jobs SET data=NULL,response=NULL,done=? WHERE event=?",
                   (time.time(), job["event"]))


def step(db, job):
    user, channel, root, text = json.loads(cipher.decrypt(job["data"]))
    link = bindings().get(user)
    if not link or job["route"] != route_id(link, channel, root):
        finish(db, job)
        return
    headers = {"Authorization": "Bearer " + link["api_key"]}
    rid = job["response"]
    if not rid:
        body = dict(model=link["agent"], input=text, background=True, store=True)
        head = db.execute("SELECT response FROM heads WHERE route=?", (job["route"],)).fetchone()
        if head:
            body["previous_response_id"] = head[0]
        headers["Idempotency-Key"] = "slack-" + team + "-" + job["event"]
        result = http.post(endpoint, headers=headers, json=body)
    else:
        result = http.get(endpoint + "/" + quote(rid, safe=""), headers=headers)
    if result.status_code in (408, 429) or result.status_code >= 500:
        return max(10, int(result.headers.get("Retry-After", "10")))
    if not result.is_success:
        send(channel, root, "LibreChat rejected this turn. Contact your administrator.")
        finish(db, job)
        return
    response = result.json()
    if not rid:
        rid = response["id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", rid):
            raise ValueError("Invalid response ID")
        with db:
            db.execute("UPDATE jobs SET response=? WHERE event=?", (rid, job["event"]))
        return 2
    if response["id"] != rid:
        raise ValueError("Unexpected response")
    status = response["status"]
    if status in ("queued", "in_progress"):
        if response.get("required_action") and not job["notified"]:
            send(channel, root, "This request needs your review in LibreChat at " + origin)
            with db:
                db.execute("UPDATE jobs SET notified=1 WHERE event=?", (job["event"],))
        return 15 if response.get("required_action") else 3
    if status != "completed":
        send(channel, root, "The agent could not complete this turn.")
        finish(db, job)
        return
    answer = "\n".join(part["text"] for item in response.get("output", [])
                       if item.get("type") == "message" and item.get("role") == "assistant"
                       for part in item.get("content", []) if part.get("type") == "output_text")
    answer = answer or "The agent returned no text."
    if len(answer) > 38000:
        answer = answer[:38000] + "\n[Truncated. Open LibreChat for the complete answer.]"
    if bindings().get(user) != link:
        return 1
    send(channel, root, answer)
    finish(db, job, rid)


def run():
    bindings()
    with closing(database()) as db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS jobs(
            seq INTEGER PRIMARY KEY, event TEXT UNIQUE, route TEXT, data BLOB,
            response TEXT, notified INTEGER DEFAULT 0, due REAL DEFAULT 0, done REAL);
          CREATE INDEX IF NOT EXISTS pending ON jobs(route,seq) WHERE done IS NULL;
          CREATE TABLE IF NOT EXISTS heads(route TEXT PRIMARY KEY, response TEXT);
        """)
        socket = SocketModeClient(app_token=secret("app_token"), web_client=api, concurrency=1)
        socket.socket_mode_request_listeners.append(enqueue)
        socket.connect()
        cleanup = 0
        while True:
            now = time.time()
            if now >= cleanup:
                with db:
                    db.execute("DELETE FROM jobs WHERE done < ?", (now - 30 * 86400,))
                cleanup = now + 86400
            job = db.execute("""
              SELECT * FROM jobs j WHERE done IS NULL AND due<=?
              AND NOT EXISTS (SELECT 1 FROM jobs p WHERE p.route=j.route
                              AND p.done IS NULL AND p.seq<j.seq)
              ORDER BY due, seq LIMIT 1""", (now,)).fetchone()
            if not job:
                time.sleep(0.5)
                continue
            try:
                delay = step(db, job)
            except SlackApiError as error:
                delay = 60
                print("Slack delivery deferred", flush=True)
            except Exception as error:
                print("Turn deferred", type(error).__name__, flush=True)
                delay = 30
            if delay:
                with db:
                    db.execute("UPDATE jobs SET due=? WHERE event=?",
                               (time.time() + delay, job["event"]))


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        raise SystemExit("Slack startup or worker failure: " + type(error).__name__) from None
