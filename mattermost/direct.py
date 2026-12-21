"""Dedicated service account routing and explicitly queued onboarding DMs."""
from collections import Counter
from datetime import datetime, timezone
import re
from threading import Lock, Thread
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

from transport import identifier, origin, posts, request


# Serialize discovery writes from the periodic refresh and the delivery loop.
discovery_lock = Lock()
identity_lock = Lock()
identity_cache = None


class UnverifiedAccount(ValueError):
    pass


def address(value):
    if (not isinstance(value, str) or len(value) > 254
            or not re.fullmatch(r"[^@\s/\\\x00-\x1f\x7f]+@[^@\s/\\\x00-\x1f\x7f]+", value)):
        raise ValueError("Invalid directory address")
    return value.lower()


def profile(config, path):
    row = request(config["base_url"] + "/api/v4/users/" + path, config["token"])
    try:
        user = identifier(row["id"])
        email = address(row["email"])
    except (KeyError, ValueError) as error:
        raise UnverifiedAccount("Missing profile evidence") from error
    if (user == config["user_id"] or row.get("email_verified") is not True
            or row.get("delete_at") != 0 or row.get("is_bot") or row.get("remote_id")):
        raise UnverifiedAccount("Unverified Mattermost account")
    return user, email


def resolve(config, email):
    """Require the site's unique email lookup and immutable ID lookup to agree."""
    email = address(email)
    user, actual = profile(config, "email/" + quote(email, safe=""))
    if actual != email or profile(config, user) != (user, email):
        raise UnverifiedAccount("Inconsistent Mattermost account")
    return user


def directory(config):
    rows = []
    for row in config["directory"]:
        uid = row["uid"]
        if not isinstance(uid, str) or not uid.strip():
            raise ValueError("Invalid directory UID")
        rows.append((uid, address(row["email"])))
    return tuple(sorted(rows))


def mappings(config, rows):
    uids = Counter(uid for uid, _ in rows)
    emails = Counter(email for _, email in rows)
    matches = []
    for uid, email in rows:
        if uids[uid] != 1 or emails[email] != 1:
            continue
        try:
            member = resolve(config, email)
        except HTTPError as error:
            if error.code != 404:
                raise
            continue
        except UnverifiedAccount:
            continue
        matches.append((member, uid, email))
    counts = Counter(member for member, _, _ in matches)
    return {member: (uid, email) for member, uid, email in matches if counts[member] == 1}


def synchronize(api, config):
    """Share one scoped snapshot across onboarding, discovery and delivery."""
    global identity_cache
    with identity_lock:
        rows = directory(config)
        scope = (config["instance"], config["user_id"], rows)
        if (identity_cache and identity_cache[0] == (scope, config["revision"])
                and time.monotonic() < identity_cache[1]):
            return dict(config, verified=identity_cache[2])
        verified = mappings(config, rows)
        updated = api("/identities", dict(
            revision=config["revision"], instance=config["instance"], account=config["user_id"],
            identities=[dict(uid=uid, member_id=member) for member, (uid, _) in verified.items()]))
        if (not updated["enabled"] or updated["base_url"] != config["base_url"]
                or updated["token"] != config["token"]
                or (updated["instance"], updated["user_id"], directory(updated)) != scope):
            raise ValueError("Directory or service changed during resolution")
        identity_cache = (scope, updated["revision"]), time.monotonic() + 60, verified
        return dict(updated, verified=verified)


def verify_member(config, member):
    _, email = config["verified"][identifier(member)]
    if resolve(config, email) != member:
        raise ValueError("Mattermost identity changed")
    return email


def cutoff(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Missing timezone")
    return stamp


def history(base, token, channel, floor):
    # Remember page boundaries, not an unbounded backlog of message bodies.
    boundaries = []
    head = None
    seen = set()
    before = None
    while True:
        page = list(posts(base, token, channel, before))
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
        batch = head if before is None else list(posts(base, token, channel, before))
        if not batch or (batch[0]["id"], batch[-1]["id"]) != (first, last):
            raise ValueError("History changed during scan")
        for post in reversed(batch):
            if post["create_at"] >= floor:
                yield post


def members(config, channel):
    """Reject partial or overlapping pages instead of trimming the audience."""
    url = f"{config['base_url']}/api/v4/channels/{channel}/members"
    users = set()
    page = 0
    while True:
        rows = request(f"{url}?page={page}&per_page=200", config["token"])
        if not isinstance(rows, list):
            raise ValueError("Invalid membership page")
        if not rows:
            break
        for row in rows:
            user = identifier(row["user_id"])
            if row["channel_id"] != channel or user in users or len(users) >= 10000:
                raise ValueError("Unreliable membership")
            users.add(user)
        page += 1
    return sorted(users)


def eligible_channel(info):
    if info["delete_at"] != 0:
        return False
    if info["type"] == "D":
        return not info.get("team_id")
    if info["type"] not in ("G", "P", "O"):
        return False
    # Directory IDs are local to the approved server.
    return ("shared" in info and (info["shared"] is False or info["shared"] is None)
            and info.get("remote_id") in (None, ""))


def snapshot(config, channel, kind):
    info = request(f"{config['base_url']}/api/v4/channels/{channel}", config["token"])
    if info["id"] != channel or info["type"] != kind or not eligible_channel(info):
        return []
    users = members(config, channel)
    if config["user_id"] not in users or (kind == "D" and len(users) != 2):
        return []
    return users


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
        if sender not in config["verified"] or sender not in config["allowed_senders"]:
            return
        key = dict(revision=config["revision"], channel_id=channel)
        routing = dict(key, sender=sender, channel_type="D", instance=config["instance"],
                       members=users)
    else:
        key = group_key(config, channel)
        name = (info.get("display_name") or info.get("name") or channel).strip()
        routing = dict(key, name=name[:512] or channel, members=users)
    route = api("/channels", routing)
    since = max(cutoff(config["receive_since"]), cutoff(route["since"]))
    if kind == "D":
        since = max(since, cutoff(config["sender_since"][sender]))
    return kind, key, routing, since, route["cursor"]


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
    for post in history(config["base_url"], config["token"], channel, floor):
        created = post["create_at"]
        occurred = datetime.fromtimestamp(created / 1000, timezone.utc)
        if occurred < since or (created == newest and post["id"] in acknowledged):
            continue
        sender = post["user_id"]
        if (sender == config["user_id"] or sender not in routing["members"]
                or post.get("type") or post.get("delete_at")
                or post.get("props", {}).get("from_webhook") or not post["message"].strip()):
            continue
        if sender not in config["verified"]:
            continue
        verify_member(config, sender)
        if snapshot(config, channel, kind) != routing["members"]:
            # Discovery must persist the changed membership before any more deliveries.
            return
        payload = dict(routing, sender=sender, message_id=post["id"], text=post["message"])
        if kind != "D":
            payload["occurred_at"] = occurred.isoformat()
        response = api("/inbound", payload)
        if response["status"] not in ("accepted", "duplicate"):
            raise ValueError("Unconfirmed inbound")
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
    if not config["receive_enabled"]:
        return
    url = f"{config['base_url']}/api/v4/users/{config['user_id']}/channels"
    channels = request(url, config["token"])
    if not isinstance(channels, list):
        raise ValueError("Incomplete channel list")
    active = {identifier(row["id"]): row for row in channels if eligible_channel(row)}
    for missing in set(config["group_channels"]) - active.keys():
        with discovery_lock:
            withdraw(api, config, identifier(missing))
    for channel, info in active.items():
        if refresh_only and info["type"] == "D":
            continue
        try:
            with discovery_lock:
                work = discover(api, config, info)
            if work and not refresh_only:
                deliver(api, config, work)
        except HTTPError as error:
            if error.code == 409:
                raise
            if (info["type"] != "D" and error.code in (403, 404)
                    and error.url.startswith(config["base_url"] + "/api/v4/")):
                with discovery_lock:
                    withdraw(api, config, channel)
            print("Channel HTTP", error.code)
        except Exception as error:
            print("Channel failed", type(error).__name__)


def onboard(api, config):
    revision = config["revision"]
    job = api("/outbound?" + urlencode({"revision": revision}))
    if job is None:
        return
    if "email" in job:
        email = address(job["email"])
        recipient = resolve(config, email)
        if config["verified"][recipient][1] != email:
            raise ValueError("Onboarding identity changed")
    else:
        recipient = identifier(job["recipient"])
        verify_member(config, recipient)
    service = config["user_id"]
    if recipient == service:
        raise ValueError("Invalid onboarding recipient")
    base = config["base_url"] + "/api/v4"
    token = config["token"]
    dm = request(base + "/channels/direct", token, [service, recipient])
    channel = identifier(dm["id"])
    if dm["type"] != "D" or snapshot(config, channel, "D") != sorted([service, recipient]):
        raise ValueError("Unverified onboarding DM")
    verify_member(config, recipient)
    # The grant is single-use. Never retry an ambiguous platform write.
    api("/outbound/" + quote(job["id"], safe=""),
        dict(revision=revision, channel_id=channel, recipient=recipient), expected_status=204)
    request(base + "/posts", token, dict(channel_id=channel, message=job["text"]))


def loop(api, action, interval):
    while True:
        try:
            config = api("")
            if config["enabled"]:
                base = origin(config["base_url"])
                if base != config["instance"]:
                    raise ValueError("Wrong site")
                config["base_url"] = base
                account = request(base + "/api/v4/users/me", config["token"])
                if account["id"] != identifier(config["user_id"]) or account.get("delete_at"):
                    raise ValueError("Wrong service account")
                action(api, synchronize(api, config))
        except HTTPError as error:
            if error.code != 403:
                print("Service HTTP", error.code)
        except Exception as error:
            print("Service failed", type(error).__name__)
        time.sleep(interval)


def poll(jarvis, bearer):
    endpoint = jarvis + "/api/v1/internal/mattermost"

    def api(path, body=None, *, expected_status=None):
        return request(endpoint + path, bearer, body, expected_status=expected_status)

    Thread(target=loop, args=(api, onboard, 10), daemon=True).start()
    # A long history replay must not starve membership refresh.
    Thread(target=loop, args=(api, lambda call, cfg: receive(call, cfg, True), 60),
           daemon=True).start()
    loop(api, receive, 10)
