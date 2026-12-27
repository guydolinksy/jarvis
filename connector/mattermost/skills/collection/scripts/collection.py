"""Page a leased personal collection and checkpoint accepted changes."""
import hashlib
import json
import time

from transport import identifier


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


def mine(job, update, session):
    config = job["config"]
    base = session.site
    channels = config["channel_ids"]
    if not isinstance(channels, list) or not channels:
        raise ValueError("Explicit channel scope required")
    channels = sorted(set(identifier(channel) for channel in channels))
    account = session.account()
    user = identifier(account["id"])
    if account.get("delete_at") or account.get("is_bot") or user != config.get("user_id", user):
        raise ValueError("Invalid personal account")
    scope = digest([job["user_id"], config.get("config_id"), base, user, channels])
    cursor = job["checkpoint"]
    if cursor.get("account", user) != user:
        raise ValueError("Personal token owner changed")
    if cursor.get("scope") != scope:
        cursor = {}
    # Completed channel positions survive a new job. In-flight pagination does not.
    positions = dict(cursor.get("positions", {}))
    if cursor.get("job") != job["job_id"]:
        cursor = {}
    index = cursor.get("index", 0)
    before = cursor.get("before")
    newest = cursor.get("newest", 0)
    renewed = time.monotonic()
    while index < len(channels):
        if time.monotonic() - renewed >= 40:
            update("heartbeat")
            renewed = time.monotonic()
        channel = channels[index]
        member = session.member(channel, user)
        if member["user_id"] != user or member["channel_id"] != channel:
            raise ValueError("Channel membership required")
        floor = positions.get(channel, 0)
        incremental = bool(floor and before is None)
        if incremental:
            page = list(session.posts(channel, since=floor))
            # A capped 'since' response may omit changes and cannot be paged.
            if len(page) > 50:
                incremental = False
        if not incremental:
            page = list(session.posts(channel, before))
        items = []
        for post in page:
            changed = max(post["create_at"], post.get("update_at", 0), post.get("delete_at", 0))
            if before is None:
                # Do not move past new arrivals while walking older pages.
                newest = max(newest, changed)
            if changed > floor and (post.get("delete_at") or post.get("message", "").strip()):
                items.append(record(post))
        if page and not incremental:
            if page[-1]["id"] == before:
                raise ValueError("Pagination stalled")
            before = page[-1]["id"]
        else:
            positions[channel] = max(floor, newest)
            index += 1
            before = None
            newest = 0
        cursor = dict(job=job["job_id"], account=user, scope=scope, index=index, before=before,
                      newest=newest, positions=positions.copy())
        update("page", checkpoint=cursor, records=items, page_id=digest([cursor, items]))
