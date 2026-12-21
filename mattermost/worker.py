"""Pull Mattermost posts for backend-issued, user-scoped mining jobs."""
import hashlib
import json
import os
import re
import time
from urllib.error import HTTPError
from threading import Thread

from actions import listen
from direct import poll
from transport import identifier, origin, posts, request


def record(post):
    deleted = bool(post.get("delete_at"))
    item = {
        "record_id": post["id"],
        "operation": "delete" if deleted else "upsert",
        "provenance": {name: post.get(name) for name in
                       ("channel_id", "user_id", "root_id", "create_at", "update_at", "delete_at")},
    }
    if not deleted:
        item["content"] = post["message"]
    return item


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def mine(job, update):
    config = job["config"]
    base = config["base_url"].rstrip("/")
    token = job["credentials"]["token"]
    channels = config["channel_ids"]
    if not isinstance(channels, list) or not channels:
        raise ValueError("Explicit channel scope required")
    channels = sorted(set(identifier(channel) for channel in channels))
    user = identifier(request(base + "/api/v4/users/me", token)["id"])
    scope = digest([base, user, channels])
    cursor = job["checkpoint"]
    if cursor.get("scope") != scope or cursor.get("job") != job["job_id"]:
        cursor = {}
    index = cursor.get("index", 0)
    before = cursor.get("before")
    renewed = time.monotonic()
    while index < len(channels):
        if time.monotonic() - renewed >= 40:
            update("heartbeat")
            renewed = time.monotonic()
        channel = channels[index]
        member = request(f"{base}/api/v4/channels/{channel}/members/{user}", token)
        if member["user_id"] != user or member["channel_id"] != channel:
            raise ValueError("Channel membership required")
        page = list(posts(base, token, channel, before))
        items = [record(p) for p in page if p.get("delete_at") or p.get("message", "").strip()]
        if page:
            if page[-1]["id"] == before:
                raise ValueError("Pagination stalled")
            before = page[-1]["id"]
        else:
            index += 1
            before = None
        cursor = dict(job=job["job_id"], scope=scope, index=index, before=before)
        update("page", checkpoint=cursor, records=items, page_id=digest([cursor, items]))


def handle(api, job, endpoint):
    job_id = job["job_id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
        raise ValueError("Invalid job ID")

    def update(action, **fields):
        api(f"/{job_id}/{action}", {"lease": job["lease"], **fields})

    try:
        mine(job, update)
    except HTTPError as error:
        if error.code == 409 and error.url.startswith(endpoint + "/"):
            return
        retry = error.code in (408, 425, 429) or error.code >= 500
    except (ValueError, TypeError, KeyError):
        retry = False
    except OSError:
        retry = True
    else:
        update("finish", success=True, retryable=False)
        return
    update("finish", success=False, retryable=retry)


def run():
    jarvis = origin(os.environ["JARVIS_URL"])
    endpoint = jarvis + "/api/v1/workers/mattermost"
    service_token = os.environ["JARVIS_WORKER_TOKEN"]

    services = {}
    actions = listen(services)
    Thread(target=poll, args=(jarvis, service_token, services, actions), daemon=True).start()

    def api(path, body):
        return request(endpoint + path, service_token, body)

    while True:
        try:
            claimed = api("/claim", {})
            if claimed:
                try:
                    handle(api, claimed, endpoint)
                finally:
                    del claimed
                continue
        except Exception as error:
            print("Worker request failed", type(error).__name__, getattr(error, "code", ""))
        time.sleep(5)


if __name__ == "__main__":
    run()
