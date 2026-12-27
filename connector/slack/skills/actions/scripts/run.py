import asyncio
import re

import httpx

from access import check_existing_dm
from adapter.blocks import ACTION, BUTTON_TOKEN, edit_buttons
from adapter.web import InvalidJob, digest, slack_get, timestamp


def click_target(payload, app, cfg, route):
    action, = payload["actions"]
    post, container = payload["message"], payload["container"]
    token = action["value"]
    channel, sender = payload["channel"]["id"], payload["user"]["id"]
    team, service = cfg["team_id"], cfg["user_id"]
    ts = timestamp(post["ts"])
    if (not isinstance(post["text"], str)
            or sum(block["type"] == "rich_text" for block in post["blocks"]) != 1
            or not any(button.get("action_id") == action["action_id"] and button.get("value") == token
                       for block in post["blocks"] if block["type"] == "actions"
                       and block["block_id"] == action["block_id"]
                       for button in block["elements"] if button["type"] == "button")):
        raise InvalidJob
    if (payload["type"] != "block_actions" or payload["api_app_id"] != app
            or payload["team"]["id"] != team or payload["user"].get("team_id", team) != team
            or not re.fullmatch(r"D[A-Z0-9]{1,63}", channel)
            or container["type"] != "message" or container.get("is_ephemeral")
            or container["channel_id"] != channel or container["message_ts"] != ts
            or post["user"] != service or post.get("team", team) != team
            or post.get("app_id", app) != app or (post.get("bot_profile") or {}).get("app_id", app) != app
            or action["type"] != "button" or not BUTTON_TOKEN.fullmatch(token)
            or action["action_id"] != ACTION + route + "." + digest(token)
            or not re.fullmatch(r"[UW][A-Z0-9]{1,63}", sender) or sender == service):
        raise InvalidJob
    return dict(channel_id=channel, message_id=ts, sender=sender,
                callback_id=payload["trigger_id"], callback_data=token)


async def update_buttons(be, slack, route, target, post, state):
    # Keep the original rich text but never restore buttons from a stale interaction.
    retry = True
    while True:
        buttons = state["buttons"]
        if any(b["callback_data"] == target["callback_data"] for b in buttons):
            raise InvalidJob
        try:
            await edit_buttons(slack, route, target["channel_id"], target["message_id"], post, buttons)
        except httpx.HTTPStatusError as exc:
            # Only a definite rate-limit rejection permits another edit.
            if not retry or exc.response.status_code != 429:
                raise
            retry = False
            delay = int(exc.response.headers.get("Retry-After", "60"))
            await asyncio.sleep(max(1, delay))
            state = (await be.post("slack/buttons/state", json=target)).raise_for_status().json()
            continue
        current = (await be.post("slack/buttons/state", json=target)).raise_for_status().json()
        if current["version"] == state["version"]:
            return
        if current["version"] < state["version"] or len(current["buttons"]) >= len(buttons):
            raise InvalidJob
        state = current


async def handle_click(be, resolver, route, app, payload, cfg, slack, check_session):
    target = click_target(payload, app, cfg, route)
    identity = await slack_get(slack, "auth.test")
    if (identity["team_id"] != cfg["team_id"] or identity["user_id"] != cfg["user_id"]
            or identity["bot_id"] != payload["message"]["bot_id"]):
        raise InvalidJob
    await check_existing_dm(slack, cfg, target["channel_id"], target["sender"], pinned=True)
    cfg, _, matched = await resolver.resolve(be, slack, cfg, check_session, fresh=True)
    if target["sender"] not in matched:
        raise InvalidJob
    target["revision"] = cfg["revision"]
    response = await be.post("slack/buttons/click", json=target)
    state = response.raise_for_status().json()
    if type(state["accepted"]) is not bool:
        raise InvalidJob
    await update_buttons(be, slack, route, target, payload["message"], state)
