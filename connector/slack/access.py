"""Shared personal scope and service DM authorization checks."""
import re
import time

from jarvis_common.codec import normalize_email

from adapter.web import ChatNotFound, InvalidJob, Unreachable, info, pages


def log_contract_error(response):
    if response.status_code not in (409, 422):
        return
    # Only name known fields. Backend error bodies may contain private data.
    for field in ("poll_interval_seconds", "sync_interval_seconds", "config_id"):
        if field in response.text:
            print(f"Slack backend rejected configuration field {field}", flush=True)
            break


def personal_account(cfg, token):
    team, user, channels = cfg["team_id"], cfg["user_id"], cfg["channel_ids"]
    if not (re.fullmatch(r"T[A-Z0-9]{1,63}", team) and re.fullmatch(r"[UW][A-Z0-9]{1,63}", user)
            and isinstance(channels, list) and 0 < len(channels) <= 1000
            and len(set(channels)) == len(channels)
            and all(re.fullmatch(r"[CDG][A-Z0-9]{1,63}", c) for c in channels)
            and re.fullmatch(r"xoxp-[!-~]+", token)):
        raise InvalidJob
    return team, user, channels


def mailbox(value):
    value = normalize_email(value)
    if len(value) > 254:
        return None
    if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", value) or not value.isprintable():
        return None
    return value


async def membership(slack, channel, service):
    started = time.monotonic()
    members = set()
    async for member in pages(slack, "conversations.members", "members", channel=channel):
        if not re.fullmatch(r"[UW][A-Z0-9]{1,63}", member) or member in members:
            raise InvalidJob
        members.add(member)
        if len(members) > 10000:
            raise InvalidJob
    if time.monotonic() - started >= 240:
        raise InvalidJob
    return sorted(members) if service in members else []


def resolve_recipient(cfg, job):
    if "email" in job:
        email = mailbox(job["email"])
        matches = [member for member, address in cfg["_matched"].items() if address == email]
        if len(matches) != 1:
            raise InvalidJob
        recipient = matches[0]
        if job.get("recipient") not in (None, recipient):
            raise InvalidJob
    else:
        recipient = job["recipient"]
        if recipient not in cfg["_matched"]:
            raise InvalidJob
    if not re.fullmatch(r"[UW][A-Z0-9]{1,63}", recipient) or recipient == cfg["user_id"]:
        raise InvalidJob
    return recipient


async def check_existing_dm(slack, cfg, channel, peer, *, pinned):
    if not re.fullmatch(r"D[A-Z0-9]+", channel):
        raise InvalidJob
    data = await info(slack, "conversations.info", channel=channel)
    if pinned and data.get("ok") is False and data.get("error") == "channel_not_found":
        raise ChatNotFound
    chat = data["channel"]
    if (data.get("ok") is not True or chat["id"] != channel or chat.get("user") != peer
            or chat.get("is_im") is not True or chat.get("is_mpim") or chat.get("is_archived")
            or chat.get("is_ext_shared") or chat.get("is_org_shared")
            or chat.get("context_team_id", cfg["team_id"]) != cfg["team_id"]):
        raise InvalidJob
    service = cfg["user_id"]
    try:
        roster = await membership(slack, channel, service)
    except Unreachable:
        if pinned:
            raise
        raise InvalidJob
    if roster != sorted([service, peer]):
        raise InvalidJob
