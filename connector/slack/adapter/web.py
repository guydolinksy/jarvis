"""Slack Web API sessions, pagination, timestamps and provider errors."""
import asyncio
import hashlib
import json
import re
from datetime import datetime

import httpx


class InvalidJob(Exception):
    """A configuration, authorization or permanent request error."""


class Unreachable(InvalidJob):
    """Slack explicitly rejected the destination."""


class ChatNotFound(Unreachable):
    """Slack explicitly reported that the targeted DM is missing."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def client(token, tls):
    return httpx.AsyncClient(base_url="https://slack.com/api/", timeout=30,
                             headers={"Authorization": "Bearer " + token},
                             verify=tls, trust_env=False)


def personal_client(token, tls):
    return httpx.Client(base_url="https://slack.com/api/", timeout=10, verify=tls,
                        headers={"Authorization": "Bearer " + token},
                        trust_env=False, follow_redirects=False)


def post_personal(slack, channel, text):
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return slack.post("chat.postMessage", json=dict(
        channel=channel, text=text, mrkdwn=False, parse="none", link_names=False,
        unfurl_links=False, unfurl_media=False))


async def info(slack, method, **params):
    response = await slack.get(method, params=params)
    return response.raise_for_status().json()


async def send(slack, body):
    return await slack.post("chat.postMessage", json=body)


async def send_notice(slack, channel, text):
    sent = await send(slack, dict(channel=channel, text=text, mrkdwn=False, parse="none",
                                  unfurl_links=False, unfurl_media=False))
    receipt = sent.raise_for_status().json()
    if receipt.get("ok") is not True or receipt.get("channel") != channel:
        raise InvalidJob


async def slack_get(client, method, *, replay=True, **params):
    while True:
        result = await client.get(method, params=params)
        if result.status_code == 429:
            await asyncio.sleep(max(1, int(result.headers.get("Retry-After", "60"))))
            continue
        result.raise_for_status()
        data = result.json()
        if data.get("ok"):
            return data
        if data.get("error") in {"internal_error", "fatal_error", "service_unavailable",
                                "request_timeout", "ratelimited"}:
            raise RuntimeError("Slack unavailable")
        if (method == "conversations.members" and data.get("ok") is False
                and data.get("error") == "channel_not_found" and params["channel"].startswith("D")):
            raise ChatNotFound
        if replay and data.get("error") == "invalid_cursor" and params.get("cursor"):
            # Slack cursors expire. Replay this channel or thread from its beginning.
            del params["cursor"]
            continue
        raise InvalidJob


def personal_lookup(slack, method, **params):
    response = slack.get(method, params=params)
    if response.status_code in (401, 403):
        raise InvalidJob
    response.raise_for_status()
    data = response.json()
    if data.get("ok") is True:
        return data
    if data.get("error") in {"invalid_auth", "token_revoked", "token_expired", "account_inactive",
                             "missing_scope", "channel_not_found", "not_in_channel", "no_permission"}:
        raise InvalidJob
    raise RuntimeError("Slack lookup unavailable")


def slack_time(iso):
    date = datetime.fromisoformat(iso)
    if date.utcoffset() is None:
        raise InvalidJob
    return f"{int(date.timestamp())}.{date.microsecond:06d}"


def timestamp(value):
    if not re.fullmatch(r"[0-9]{10}\.[0-9]{6}", value):
        raise InvalidJob
    return value


async def pages(slack, method, key, **params):
    cursor = ""
    seen = set()
    while True:
        data = await slack_get(slack, method, replay=False, limit=100, cursor=cursor, **params)
        for item in data[key]:
            yield item
        cursor = (data.get("response_metadata") or {}).get("next_cursor", "")
        if not cursor and not data.get("has_more"):
            return
        if not cursor or cursor in seen:
            raise InvalidJob
        seen.add(cursor)


def check_destination(result):
    if result.get("ok") is False and result.get("error") in {
            "user_not_found", "users_not_found", "user_disabled", "user_is_blocked",
            "cannot_dm_user", "cannot_dm_bot"}:
        raise Unreachable


async def open_dm(slack, recipient):
    opened = await slack.post("conversations.open", json={"users": recipient, "return_im": True})
    opened.raise_for_status()
    result = opened.json()
    check_destination(result)
    dm = result["channel"]
    if (result.get("ok") is not True or dm.get("is_im") is not True or dm.get("user") != recipient
            or dm.get("is_mpim") or dm.get("is_ext_shared") or not re.fullmatch(r"D[A-Z0-9]+", dm["id"])):
        raise InvalidJob
    return dm["id"]


async def post_reply(slack, channel, text, *, thread=None):
    body = dict(channel=channel, mrkdwn=False, parse="none", link_names=False,
                unfurl_links=False, unfurl_media=False)
    if thread is not None:
        body["thread_ts"] = thread
    # Escape Slack control characters even with mention parsing disabled.
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    body["text"] = text if len(text) <= 40000 else text[:39999] + "…"
    sent = await send(slack, body)
    sent.raise_for_status()
    receipt = sent.json()
    if receipt.get("ok") is False and receipt.get("error") == "channel_not_found":
        raise ChatNotFound
    check_destination(receipt)
    if receipt.get("ok") is not True or receipt.get("channel") != body["channel"]:
        raise InvalidJob
    timestamp(receipt["ts"])
