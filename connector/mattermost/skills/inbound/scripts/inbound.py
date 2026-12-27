"""Discover channels and forward eligible messages in cursor order."""
from concurrent.futures import CancelledError
from datetime import datetime, timezone
import json
import os
from urllib.error import HTTPError

from skills.directory.scripts.directory import (
    IneligibleAccount, direct_peer, eligible_channel, snapshot, verify_member,
)
from transport import identifier


def opt_in_channels():
    names = json.loads(os.environ.get("REQUIRE_OPT_IN_CHANNELS", "[]"))
    if not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("REQUIRE_OPT_IN_CHANNELS must be a JSON array of nonblank channel names")
    return frozenset(name.strip() for name in names)


OPT_IN_CHANNELS = opt_in_channels()


def cutoff(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Missing timezone")
    return stamp


def history(session, channel, floor):
    # Remember page boundaries, not an unbounded backlog of message bodies.
    boundaries = []
    head = None
    seen = set()
    before = None
    while True:
        page = list(session.posts(channel, before))
        if not page:
            break
        if before is None:
            head = page
        boundaries.append((before, page[0]["id"], page[-1]["id"]))
        if page[-1]["create_at"] < floor:
            break
        before = page[-1]["id"]
        if before in seen:
            raise ValueError("Pagination stalled")
        seen.add(before)

    for before, first, last in reversed(boundaries):
        batch = head if before is None else list(session.posts(channel, before))
        if not batch or (batch[0]["id"], batch[-1]["id"]) != (first, last):
            raise ValueError("History changed during scan")
        for post in reversed(batch):
            if post["create_at"] >= floor:
                yield post


def group_key(config, channel):
    return dict(revision=config["revision"], instance=config["instance"],
                channel_id=channel, channel_type="group")


def withdraw(api, config, channel):
    api("/channels", dict(group_key(config, channel), name=channel, members=[]))


def discover(api, config, info):
    channel = identifier(info["id"])
    kind = info["type"]
    users = snapshot(config, channel, kind)
    if not users:
        if kind != "D":
            withdraw(api, config, channel)
        return
    if kind == "D":
        sender = next(user for user in users if user != config["user_id"])
        key = dict(revision=config["revision"], channel_id=channel)
        routing = dict(key, sender=sender, channel_type="D", instance=config["instance"],
                       members=users, verified_email=direct_peer(config, sender))
    else:
        key = group_key(config, channel)
        name = (info.get("display_name") or info.get("name") or channel).strip()
        routing = dict(key, name=name[:512] or channel, members=users)
    discovery = routing
    if kind != "D":
        discovery = dict(routing, require_opt_in=info.get("name") in OPT_IN_CHANNELS)
    route = api("/channels", discovery)
    since = max(cutoff(config["receive_since"]), cutoff(route["since"]))
    return kind, key, routing, since, route["cursor"]


def reply_walk_in_error(config, routing, text):
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        return
    channel = routing["channel_id"]
    if (direct_peer(config, routing["sender"]) != routing["verified_email"]
            or snapshot(config, channel, "D") != routing["members"]):
        raise IneligibleAccount("Mattermost DM changed before reply")
    # Only the first acceptance authorizes a write. A replay returns duplicate.
    post = config["session"].publish(dict(channel_id=channel, message=text))
    identifier(post["id"])
    if (post["channel_id"] != channel or post["user_id"] != config["user_id"]
            or post["message"] != text or post.get("delete_at") != 0):
        raise ValueError("Unconfirmed walk-in reply")


def deliver(api, config, work):
    kind, key, routing, since, previous = work
    channel = key["channel_id"]
    floor = int(since.timestamp() * 1000)
    newest = None
    acknowledged = set()
    if previous is not None:
        stamp, *ids = previous.split(",")
        newest = int(stamp)
        acknowledged = {identifier(item) for item in ids}
        floor = max(floor, newest)
    for post in history(config["session"], channel, floor):
        created = post["create_at"]
        occurred = datetime.fromtimestamp(created / 1000, timezone.utc)
        if occurred < since or (created == newest and post["id"] in acknowledged):
            continue
        sender = post["user_id"]
        if (sender == config["user_id"] or sender not in routing["members"]
                or post.get("type") or post.get("delete_at")
                or post.get("props", {}).get("from_webhook") or not post["message"].strip()):
            continue
        if kind == "D":
            if sender != routing["sender"] or direct_peer(config, sender) != routing["verified_email"]:
                raise IneligibleAccount("Mattermost peer changed during delivery")
        else:
            if sender not in config["verified"]:
                continue
            verify_member(config, sender)
        if snapshot(config, channel, kind) != routing["members"]:
            # Discovery must persist the changed membership before any more deliveries.
            return
        payload = dict(routing, sender=sender, message_id=post["id"], text=post["message"],
                       thread=identifier(post["root_id"]) if post.get("root_id") else None,
                       occurred_at=occurred.isoformat())
        response = api("/inbound", payload)
        if response["status"] not in ("accepted", "duplicate"):
            raise ValueError("Unconfirmed inbound")
        if kind == "D" and response["status"] == "accepted" and "walk_in_error" in response:
            reply_walk_in_error(config, routing, response["walk_in_error"])
        if newest is None or created > newest:
            newest = created
            acknowledged.clear()
        if created == newest and len(acknowledged) < 150:
            acknowledged.add(post["id"])

    if newest is not None:
        cursor = ",".join([str(newest), *sorted(acknowledged)])
        if cursor != previous:
            api("/cursor", dict(key, previous=previous, cursor=cursor))


def receive(api, config, refresh_only=False):
    channels = config["session"].channels(config["user_id"])
    if not isinstance(channels, list):
        raise ValueError("Incomplete channel list")
    active = {identifier(row["id"]): row for row in channels if eligible_channel(row)}
    for missing in set(config["group_channels"]) - active.keys():
        with api.discovery_lock:
            withdraw(api, config, identifier(missing))
    for channel, info in active.items():
        if refresh_only and info["type"] == "D":
            continue
        try:
            with api.discovery_lock:
                work = discover(api, config, info)
            if work and not refresh_only:
                deliver(api, config, work)
        except CancelledError:
            raise
        except HTTPError as error:
            if error.code == 409:
                raise
            if (info["type"] != "D" and error.code in (403, 404)
                    and error.url.startswith(config["base_url"] + "/api/v4/")):
                with api.discovery_lock:
                    withdraw(api, config, channel)
            print("Channel HTTP", error.code)
        except Exception as error:
            print("Channel failed", type(error).__name__)


def refresh_groups(api, config):
    receive(api, config, refresh_only=True)
