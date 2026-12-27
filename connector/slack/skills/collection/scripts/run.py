from adapter.web import InvalidJob, digest, slack_get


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


async def mine(slack, account, job, update):
    team, user, channels = account
    scope = digest([job["job_id"], job["user_id"], team, user, channels])
    state = job["checkpoint"]
    if state.get("scope") != scope:
        state = {"scope": scope, "index": 0}
    identity = await slack_get(slack, "auth.test")
    if identity.get("team_id") != team or identity.get("user_id") != user or identity.get("bot_id"):
        raise InvalidJob
    while state["index"] < len(channels):
        channel = channels[state["index"]]
        roots = state.get("threads", [])
        params = {"channel": channel, "limit": 15}
        if roots:
            params["ts"] = roots[0]
        cursor = state.get("reply_cursor" if roots else "cursor")
        if cursor:
            params["cursor"] = cursor
        data = await slack_get(slack, "conversations.replies" if roots
                               else "conversations.history", **params)
        messages = data["messages"]
        following = (data.get("response_metadata") or {}).get("next_cursor", "")
        if data.get("has_more") and not following:
            raise RuntimeError("Incomplete Slack pagination")
        next_state = dict(state)
        if roots:
            next_state["reply_cursor"] = following
            if not following:
                next_state["threads"] = roots[1:]
        else:
            next_state["cursor"] = following
            next_state["threads"] = [m["ts"] for m in messages if m.get("reply_count")
                                     and m.get("thread_ts", m["ts"]) == m["ts"]]
        if not next_state["threads"] and not next_state.get("cursor"):
            next_state = {"scope": scope, "index": state["index"] + 1}
        records = {}
        for msg in messages:
            if roots and msg["ts"] == roots[0]:
                continue
            item = record(team, channel, msg)
            if item:
                records[item["record_id"]] = item
        page = {"records": list(records.values()), "checkpoint": next_state}
        await update("page", page_id=digest([state, page]), **page)
        state = next_state
