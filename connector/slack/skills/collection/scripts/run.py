import time

from adapter.web import InvalidJob, digest, slack_get, timestamp


def record(team, channel, event):
    msg = event.get("message") if event.get("subtype") == "message_changed" else event
    deleted = event.get("subtype") in {"message_deleted", "tombstone"}
    ts = event.get("deleted_ts") or msg["ts"]
    provenance = {"platform": "slack", "team_id": team, "channel_id": channel, "ts": ts}
    for key in ("user", "bot_id", "thread_ts"):
        if msg.get(key):
            provenance[key] = msg[key]
    item = {"record_id": f"{team}:{channel}:{ts}", "provenance": provenance}
    if deleted:
        return dict(item, operation="delete")
    if msg.get("text"):
        return dict(item, operation="upsert", content=msg["text"])
    return None


def start_pass(job, team, user, channels):
    scope = digest([job["user_id"], job["config"]["config_id"], team, user, channels])
    state = job["checkpoint"]
    if state.get("scope") != scope:
        state = {}
    if state.get("job_id") == job["job_id"]:
        return state
    # Only the last acknowledged channel completes the window. A replacement
    # job during a partial pass starts again at the previous completed cutoff.
    since = state.get("since")
    if state.get("index") == len(channels):
        since = state["through"]
    through = f"{time.time() - 2:.6f}"
    if since and through <= since:
        raise RuntimeError("Slack collection clock has not advanced")
    return dict(scope=scope, job_id=job["job_id"], index=0, since=since, through=through, page=0)


def in_window(event, since, through):
    # Tombstones may carry only the original message timestamp.
    if event.get("subtype") in {"message_deleted", "tombstone"}:
        return True
    msg = event["message"] if event.get("subtype") == "message_changed" else event
    edited = (msg.get("edited") or {}).get("ts")
    changed = timestamp(edited or event.get("ts") or msg["ts"])
    return (since is None or since < changed) and changed <= through


async def mine(slack, account, job, update):
    team, user, channels = account
    identity = await slack_get(slack, "auth.test")
    if identity.get("team_id") != team or identity.get("user_id") != user or identity.get("bot_id"):
        raise InvalidJob
    state = start_pass(job, team, user, channels)
    while state["index"] < len(channels):
        channel = channels[state["index"]]
        roots = state.get("threads", [])
        # A lower bound on creation time would hide older roots and edits.
        params = dict(channel=channel, limit=15, latest=state["through"], inclusive=True)
        if roots:
            params["ts"] = roots[0]
        cursor = state.get("reply_cursor" if roots else "cursor")
        if cursor:
            params["cursor"] = cursor
        data = await slack_get(slack, "conversations.replies" if roots
                               else "conversations.history", **params)
        messages = data["messages"]
        following = (data.get("response_metadata") or {}).get("next_cursor", "")
        if (data.get("has_more") and not following) or (cursor and following == cursor):
            raise RuntimeError("Incomplete Slack pagination")
        # Distinguish acknowledged replay pages after an expired Slack cursor.
        next_state = dict(state, page=state["page"] + 1)
        if roots:
            next_state["reply_cursor"] = following
            if not following:
                next_state["threads"] = roots[1:]
        else:
            next_state["cursor"] = following
            next_state["threads"] = [m["ts"] for m in messages if m.get("reply_count")
                                     and m.get("thread_ts", m["ts"]) == m["ts"]]
        if not next_state["threads"] and not next_state.get("cursor"):
            next_state["index"] += 1
            for key in ("cursor", "reply_cursor", "threads"):
                next_state.pop(key, None)
        records = {}
        for msg in messages:
            if roots and msg["ts"] == roots[0]:
                continue
            if not in_window(msg, state["since"], state["through"]):
                continue
            item = record(team, channel, msg)
            if item:
                records[item["record_id"]] = item
        page = {"records": list(records.values()), "checkpoint": next_state}
        await update("page", page_id=digest([state, page]), **page)
        state = next_state
