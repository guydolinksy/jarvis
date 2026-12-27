"""Verify continuity and discharge private and direct claims once."""
from urllib.error import HTTPError
from urllib.parse import quote

from actions import reply_body
from skills.directory.scripts.directory import (
    IneligibleAccount, address, check_peer, direct_peer, eligible_channel,
    members, onboarding_target, profile, resolve,
)
from transport import cancel_event, identifier, native_error_id


class UnreachableAccount(ValueError):
    pass


class MissingDM(UnreachableAccount):
    pass


def private_target(api, config, job):
    email = address(job["email"])
    peer = job["recipient"]
    if "channel_id" in job:
        # A pinned primary authorizes only this existing DM, even if it vanished.
        channel = identifier(job["channel_id"])
        return verify_existing_dm(config, dict(channel_id=channel, recipient=identifier(peer),
                                               email=email, message_id=None))
    if peer is not None:
        identifier(peer)
    # A generic HTTP 404 does not establish a missing recipient.
    try:
        member = resolve(config, email)
    except HTTPError as error:
        if error.code == 404 and native_error_id(error) in {
            "store.sql_user.get_by_email.app_error", "store.sql_user.get.app_error",
            "app.user.get_by_email.app_error", "app.user.get.app_error",
            "api.user.get_by_email.not_found.app_error", "api.user.get.not_found.app_error",
        }:
            raise UnreachableAccount from error
        raise
    if peer is not None and member != peer:
        raise IneligibleAccount("Changed private recipient")
    _, _, channel = onboarding_target(api, config, {"recipient": member}, private_email=email)
    return channel


def existing_dm_id(config, peer):
    service = config["user_id"]
    rows = config["session"].channels(config["user_id"])
    if not isinstance(rows, list):
        raise IneligibleAccount("Incomplete channel list")
    matches = []
    for row in rows:
        if row["type"] not in ("D", "O", "P", "G") or type(row["delete_at"]) is not int:
            raise IneligibleAccount("Invalid channel list")
        if row["type"] != "D" or row["delete_at"] > 0:
            continue
        # Mattermost names a direct channel with the two sorted native IDs.
        pair = [identifier(part) for part in row["name"].split("__")]
        if len(pair) != 2 or service not in pair or pair != sorted(pair) or not eligible_channel(row):
            raise IneligibleAccount("Inconsistent DM directory")
        if peer in pair:
            matches.append(identifier(row["id"]))
    if not matches:
        raise MissingDM("No existing DM")
    if len(matches) != 1:
        raise IneligibleAccount("Ambiguous existing DM")
    return matches[0]


def missing_channel(error):
    return error.code == 404 and native_error_id(error) in {
        "store.sql_channel.get.app_error", "app.channel.get.app_error",
        "api.channel.get.not_found.app_error", "app.post.create_post.channel_not_found.app_error",
    }


def require_existing_dm(config, channel):
    try:
        info = config["session"].channel(channel)
    except HTTPError as error:
        if missing_channel(error):
            raise MissingDM("Missing DM") from error
        raise
    if info["id"] != channel or info["type"] != "D" or info.get("team_id"):
        raise IneligibleAccount("Changed DM identity")
    if type(info["delete_at"]) is int and info["delete_at"] > 0:
        raise MissingDM("Deleted DM")
    if not eligible_channel(info):
        raise IneligibleAccount("Unverified DM")


def verify_existing_dm(config, job):
    """Use only native reads; opening a DM could manufacture continuity."""
    peer = identifier(job["recipient"])
    service = config["user_id"]
    email = address(job["email"])
    if peer == service or "text" in job:
        raise IneligibleAccount("Invalid continuity claim")
    try:
        identity = profile(config, peer)
    except HTTPError as error:
        if error.code == 404 and native_error_id(error) in {
            "store.sql_user.get.app_error", "app.user.get.app_error",
            "api.user.get.not_found.app_error",
        }:
            raise UnreachableAccount("Missing peer") from error
        raise
    if check_peer(config, peer, identity) != email:
        raise IneligibleAccount("Changed peer binding")
    channel = (existing_dm_id(config, peer) if job["channel_id"] is None
               else identifier(job["channel_id"]))
    require_existing_dm(config, channel)
    if job["message_id"] is not None:
        source = identifier(job["message_id"])
        post = config["session"].post(source)
        if (post["id"] != source or post["channel_id"] != channel or post["user_id"] != peer
                or post["delete_at"] != 0 or post.get("type")
                or (post.get("props") or {}).get("from_webhook")):
            raise IneligibleAccount("Unverified DM history")
    if members(config, channel) != sorted([service, peer]):
        raise IneligibleAccount("Unverified DM participants")
    return channel


def handle_reported_claim(api, config, job):
    path = "/replies/" + quote(job["id"], safe="") + "/result"
    status = "unknown"
    result = {"revision": config["revision"]}
    try:
        if "kind" not in job:
            send_direct(config, job)
        elif job["kind"] == "verify":
            channel = verify_existing_dm(config, job)
            if job["channel_id"] is None:
                result["channel_id"] = channel
        elif job["kind"] == "private":
            if any(key in job for key in ("channel_type", "thread", "message_id", "sender")):
                raise ValueError("Unexpected private route")
            channel = private_target(api, config, job)
            post_reply(config, channel, job["text"], private=True, pinned="channel_id" in job)
        else:
            raise ValueError("Unknown Mattermost claim")
        status = "success"
    except MissingDM:
        status = "unreachable"
        result["reason"] = "chat_not_found"
    except UnreachableAccount:
        status = "unreachable"
    finally:
        # Retired workers may report the consumed claim, never repeat a write.
        previous = cancel_event.set(None)
        try:
            api(path, dict(result, status=status))
        finally:
            cancel_event.reset(previous)


def send_reply(api, config):
    # A successful claim consumes the reply, including on a lost POST response.
    job = api("/replies/claim", {"revision": config["revision"]})
    if job is None:
        return
    handle_reported_claim(api, config, job)


def send_direct(config, job):
    if job["channel_type"] != "D":
        raise IneligibleAccount("Mattermost replies require a direct channel")
    channel = identifier(job["channel_id"])
    sender = identifier(job["sender"])
    source = identifier(job["message_id"])
    root = identifier(job["thread"]) if job["thread"] is not None else None
    text = job["text"]
    if not job["id"] or not isinstance(text, str) or not text.strip() or sender == config["user_id"]:
        raise ValueError("Invalid Mattermost reply")

    require_existing_dm(config, channel)
    original = config["session"].post(source)
    props = original.get("props") or {}
    # A verified button click is submitted using the service's skill-name post.
    skill = (original["user_id"] == config["user_id"]
             and props.get("jarvis_skill") is True and root is None)
    if (original["id"] != source or original["channel_id"] != channel
            or original["delete_at"] != 0 or original.get("type") or props.get("from_webhook")
            or (original.get("root_id") or None) != root
            or (original["user_id"] != sender and not skill)):
        raise IneligibleAccount("Changed Mattermost source")
    if root:
        parent = config["session"].post(root)
        if (parent["id"] != root or parent["channel_id"] != channel
                or parent["delete_at"] != 0 or parent.get("root_id")):
            raise IneligibleAccount("Changed Mattermost thread")

    direct_peer(config, sender)
    if members(config, channel) != sorted([config["user_id"], sender]):
        raise IneligibleAccount("Changed Mattermost DM membership")

    post_reply(config, channel, text, root)


def post_reply(config, channel, text, root=None, *, private=False, pinned=False):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty Mattermost reply")
    body = reply_body(channel, text, root)
    try:
        sent = config["session"].publish(body)
    except HTTPError as error:
        if missing_channel(error):
            if not private or pinned:
                raise MissingDM("Missing DM") from error
            raise UnreachableAccount("Missing delivery destination") from error
        if private and error.code == 403 and "user_blocked" in native_error_id(error).split("."):
            raise UnreachableAccount from error
        raise
    identifier(sent["id"])
    if (sent["channel_id"] != channel or sent["user_id"] != config["user_id"]
            or (sent.get("root_id") or None) != root or sent["message"] != body["message"]
            or sent["delete_at"] != 0):
        raise ValueError("Unconfirmed Mattermost reply")
