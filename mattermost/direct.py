"""Dedicated service account routing and explicitly queued onboarding DMs."""
from collections import Counter
from concurrent.futures import CancelledError
from datetime import datetime, timezone
import json
import os
import re
from threading import Event, Lock, Thread
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

from jarvis_common.codec import normalize_email
from jarvis_common.connector_credentials import open_credential
from pymongo import MongoClient

from actions import invitation
from transport import LOCAL_SITES, identifier, origin, pending_account, posts, request, worker_stop


def opt_in_channels():
    names = json.loads(os.environ.get("REQUIRE_OPT_IN_CHANNELS", "[]"))
    if not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("REQUIRE_OPT_IN_CHANNELS must be a JSON array of nonblank channel names")
    return frozenset(name.strip() for name in names)


OPT_IN_CHANNELS = opt_in_channels()


class UnreachableAccount(ValueError):
    pass


class MissingDM(UnreachableAccount):
    pass


class IneligibleAccount(ValueError):
    pass


def address(value):
    value = normalize_email(value)
    if (len(value) > 254
            or not re.fullmatch(r"[^@\s/\\\x00-\x1f\x7f]+@[^@\s/\\\x00-\x1f\x7f]+", value)):
        raise ValueError("Invalid directory address")
    return value


def profile(config, path):
    row = request(config["base_url"] + "/api/v4/users/" + path, config["token"])
    try:
        user = identifier(row["id"])
        email = address(row["email"])
    except (KeyError, ValueError) as error:
        raise IneligibleAccount("Missing profile evidence") from error
    if (user == config["user_id"]
            or row.get("delete_at") != 0 or row.get("is_bot") or row.get("remote_id")):
        raise IneligibleAccount("Ineligible Mattermost account")
    return user, email


def resolve(config, email):
    """Require the site's unique email lookup and immutable ID lookup to agree."""
    email = address(email)
    user, actual = profile(config, "email/" + quote(email, safe=""))
    if actual != email or profile(config, user) != (user, email):
        raise IneligibleAccount("Inconsistent Mattermost account")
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
        except IneligibleAccount:
            continue
        matches.append((member, uid, email))
    counts = Counter(member for member, _, _ in matches)
    return {member: (uid, email) for member, uid, email in matches if counts[member] == 1}


def synchronize(api, config, *, force=False):
    """Share one scoped snapshot across onboarding, discovery and delivery."""
    with api.identity_lock:
        identity_cache = api.identity_cache
        rows = directory(config)
        scope = (config["instance"], config["user_id"], rows)
        if (not force and identity_cache and identity_cache[0] == (scope, config["revision"])
                and time.monotonic() < identity_cache[1]):
            return dict(config, verified=identity_cache[2])
        verified = mappings(config, rows)
        bindings = {(config["instance"], member): uid for member, (uid, _) in verified.items()}
        if any(api.accepted_bindings.get(key, uid) != uid for key, uid in bindings.items()):
            raise ValueError("Mattermost account binding changed")
        updated = api("/identities", dict(
            revision=config["revision"], instance=config["instance"], account=config["user_id"],
            identities=[dict(uid=uid, member_id=member) for member, (uid, _) in verified.items()]))
        if (updated["base_url"] != config["base_url"]
                or updated["credential_id"] != config["credential_id"]
                or updated["token"] != config["token"]
                or (updated["instance"], updated["user_id"], directory(updated)) != scope):
            raise ValueError("Directory or service changed during resolution")
        api.accepted_bindings.update(bindings)
        api.identity_cache = (scope, updated["revision"]), time.monotonic() + 60, verified
        return dict(updated, verified=verified)


def verify_member(config, member):
    _, email = config["verified"][identifier(member)]
    if resolve(config, email) != member:
        raise ValueError("Mattermost identity changed")
    return email


def direct_peer(config, member):
    """Verify a DM peer independently of onboarding and group eligibility."""
    member = identifier(member)
    return check_peer(config, member, profile(config, member))


def check_peer(config, member, identity):
    actual, email = identity
    if actual != member or profile(config, "email/" + quote(email, safe="")) != (member, email):
        raise IneligibleAccount("Inconsistent Mattermost peer")
    mapped = config["verified"].get(member)
    if mapped is None:
        if any(address(row["email"]) == email for row in config["directory"]):
            raise IneligibleAccount("Unresolved directory match")
    elif mapped[1] != email:
        raise IneligibleAccount("Mattermost identity changed")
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
    post = request(config["base_url"] + "/api/v4/posts", config["token"],
                   dict(channel_id=channel, message=text), expected_status=201)
    identifier(post["id"])
    if (post["channel_id"] != channel or post["user_id"] != config["user_id"]
            or post["message"] != text or post.get("delete_at") != 0):
        raise ValueError("Unconfirmed walk-in reply")


def native_error_id(error):
    try:
        detail = json.loads(error.read(8192))
    except (ValueError, OSError):
        return ""
    if isinstance(detail, dict) and detail.get("status_code") == error.code:
        return str(detail.get("id", ""))
    return ""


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
    url = f"{config['base_url']}/api/v4/users/{service}/channels"
    rows = request(url, config["token"])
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
    base, token = config["base_url"] + "/api/v4", config["token"]
    try:
        info = request(base + "/channels/" + channel, token)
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
    base, token = config["base_url"] + "/api/v4", config["token"]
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
        post = request(base + "/posts/" + source, token)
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
        previous = worker_stop.set(None)
        try:
            api(path, dict(result, status=status))
        finally:
            worker_stop.reset(previous)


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

    base, token = config["base_url"] + "/api/v4", config["token"]
    require_existing_dm(config, channel)
    original = request(base + "/posts/" + source, token)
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
        parent = request(base + "/posts/" + root, token)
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
    text = text.replace("@", "@\u200b")
    if len(text) > 16000:
        text = text[:15999] + "…"
    body = dict(channel_id=channel, message=text)
    if root:
        body["root_id"] = root
    try:
        sent = request(config["base_url"] + "/api/v4/posts", config["token"], body, expected_status=201)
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
            or (sent.get("root_id") or None) != root or sent["message"] != text
            or sent["delete_at"] != 0):
        raise ValueError("Unconfirmed Mattermost reply")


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
    url = f"{config['base_url']}/api/v4/users/{config['user_id']}/channels"
    channels = request(url, config["token"])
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


def onboarding_target(api, config, job, *, private_email=None):
    revision = config["revision"]
    if "email" in job:
        email = address(job["email"])
        recipient = resolve(config, email)
        if "recipient" in job and job["recipient"] != recipient:
            raise ValueError("Onboarding identity changed")
    else:
        recipient = identifier(job["recipient"])

    if recipient not in config["verified"]:
        refreshed = api.configuration(force=True)
        if any(refreshed[key] != config[key] for key in
               ("instance", "base_url", "user_id", "credential_id", "token")):
            raise ValueError("Onboarding service changed")
        config = refreshed
    mapped = config["verified"].get(recipient)
    if mapped is None or ("email" in job and mapped[1] != email):
        raise IneligibleAccount("Unverified onboarding recipient")
    if private_email is not None and (mapped[1] != private_email or config["revision"] != revision):
        raise IneligibleAccount("Private route changed")
    if "email" not in job:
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
    return config, recipient, channel


def onboard(api, config):
    revision = config["revision"]
    job = api("/outbound?" + urlencode({"revision": revision}))
    if job is None:
        return
    path = "/outbound/" + quote(job["id"], safe="")

    def report(status):
        if "email" in job:
            # A retired worker may finish reporting its own claim, never send again.
            previous = worker_stop.set(None)
            try:
                api(path + "/result", dict(revision=revision, status=status), expected_status=204)
            finally:
                worker_stop.reset(previous)

    try:
        config, recipient, channel = onboarding_target(api, config, job)
        skills = job["skills"] if "email" in job else []
        body, pending = invitation(job["text"], skills, channel, api.actions.url)
    except Exception:
        # Even a missing or ambiguous account has a claimed job. No post was attempted.
        report("failure")
        raise

    # Refreshing identities can advance the route revision after the claim.
    grant = dict(revision=revision, channel_id=channel, recipient=recipient)
    if "email" in job and config["revision"] != revision:
        grant["refreshed_revision"] = config["revision"]
    # A stale or rejected grant must not update a newer invitation.
    try:
        api(path, grant, expected_status=204)
    except CancelledError:
        report("failure")
        raise
    try:
        post = request(config["base_url"] + "/api/v4/posts", config["token"],
                       body, expected_status=201)
    except CancelledError:
        # Transport cancellation happens before the request leaves the worker.
        report("failure")
        raise
    except HTTPError as error:
        if 400 <= error.code < 500 and error.code != 408:
            report("failure")
        raise
    # Ambiguous responses stay initiated. Never repeat the platform write.
    identifier(post["id"])
    if (post["channel_id"] != channel or post["user_id"] != config["user_id"]
            or post["message"] != body["message"] or post.get("delete_at") != 0):
        raise ValueError("Unconfirmed onboarding post")
    api.actions.save(pending, api, config, recipient, post)
    report("success")


class Service:
    """One configuration's backend client and independent polling state."""

    def __init__(self, endpoint, bearer, service_token, config_id, revision, actions):
        self.endpoint = endpoint
        self.bearer = bearer
        self.actions = actions
        self.service_token = service_token
        self.config_id = config_id
        self.revision = revision
        self.stop = Event()
        self.discovery_lock = Lock()
        self.identity_lock = Lock()
        self.account_lock = Lock()
        self.identity_cache = None
        self.accepted_bindings = {}
        self.threads = []

    def __call__(self, path, body=None, *, expected_status=None):
        response = request(self.endpoint + path, self.bearer, body,
                           expected_status=expected_status, config_id=self.config_id)
        if path in ("", "/identities"):
            if response.get("config_id", self.config_id) != self.config_id:
                raise ValueError("Wrong Mattermost configuration")
            response["token"] = self.service_token(response["credential_id"])
        return response

    def configuration(self, *, force=False):
        with self.account_lock:
            config = self("")
            base = origin(config["base_url"])
            if base != config["instance"]:
                raise ValueError("Wrong site")
            config["base_url"] = base
            if config.get("account_pending"):
                if config["revision"] != self.revision:
                    raise ValueError("Pending edit belongs to a different worker revision")
                account = pending_account(base, config["token"])
                username = account["username"]
                if account.get("delete_at") or not isinstance(username, str) or not username.strip():
                    raise ValueError("Invalid pending account")
                self("/account", dict(revision=config["revision"], user_id=identifier(account["id"]),
                                      username=username), expected_status=204)
                refreshed = self("")
                # Confirmation replaces the settings hash and credential ID.
                # The new route revision is checked by /identities before use.
                site = origin(refreshed["base_url"])
                if (refreshed.get("account_pending") or site != refreshed["instance"]
                        or (site != base and not {site, base} <= LOCAL_SITES)
                        or refreshed["token"] != config["token"] or not refreshed["revision"]):
                    raise ValueError("Account configuration changed during resolution")
                config = refreshed
                force = True
            else:
                account = request(base + "/api/v4/users/me", config["token"])
            if account["id"] != identifier(config["user_id"]) or account.get("delete_at"):
                raise ValueError("Wrong service account")
        return synchronize(self, config, force=force)

    def verify_action(self, action):
        config = self.configuration()
        sender, channel = action["user_id"], action["channel_id"]
        if (action["configuration"] != self.config_id or action["instance"] != config["instance"]
                or action["account"] != config["user_id"]
                or config["verified"].get(sender) != (action["uid"], action["email"])
                or verify_member(config, sender) != action["email"]):
            raise IneligibleAccount("Changed action binding")
        post = request(config["base_url"] + "/api/v4/posts/" + action["post_id"], config["token"])
        if (post["id"] != action["post_id"] or post["channel_id"] != channel
                or post["user_id"] != config["user_id"] or post["delete_at"] != 0):
            raise IneligibleAccount("Invalid onboarding post")
        members = snapshot(config, channel, "D")
        if members != sorted([config["user_id"], sender]):
            raise IneligibleAccount("Invalid action DM")
        routing = dict(instance=config["instance"], revision=config["revision"],
                       channel_type="D", channel_id=channel, members=members,
                       sender=sender, verified_email=action["email"])
        self("/channels", routing)
        return config, routing

    def reply(self, config, routing, name):
        channel = routing["channel_id"]
        post = request(config["base_url"] + "/api/v4/posts", config["token"],
                       dict(channel_id=channel, message=name, props={"jarvis_skill": True}),
                       expected_status=201)
        if (post["channel_id"] != channel or post["user_id"] != config["user_id"]
                or post["message"] != name or post["delete_at"] != 0):
            raise ValueError("Unconfirmed skill reply")
        # Service posts are excluded by deliver(). Only this verified path attributes
        # a click to the peer. Use the native ID for backend deduplication.
        payload = dict(routing, text=name, message_id=identifier(post["id"]),
                       occurred_at=datetime.fromtimestamp(post["create_at"] / 1000, timezone.utc).isoformat())
        if self("/inbound", payload)["status"] not in ("accepted", "duplicate"):
            raise ValueError("Unconfirmed skill delivery")

    def start(self):
        # A history replay must not starve membership refresh or invitations.
        for action, interval in ((onboard, 10), (refresh_groups, 60), (receive, 10), (send_reply, 3)):
            thread = Thread(target=self.loop, args=(action, interval), daemon=True)
            thread.start()
            self.threads.append(thread)

    def loop(self, action, interval):
        worker_stop.set(self.stop)
        while not self.stop.is_set():
            try:
                action(self, self.configuration())
            except CancelledError:
                return
            except HTTPError as error:
                print("Service HTTP", error.code)
            except Exception as error:
                print("Service failed", type(error).__name__)
            self.stop.wait(interval)


def refresh_groups(api, config):
    receive(api, config, refresh_only=True)


def list_configs(endpoint, bearer):
    rows = request(endpoint + "/configs", bearer)["configs"]
    if not isinstance(rows, list):
        raise ValueError("Incomplete Mattermost configuration list")
    configured = {}
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            print("Invalid Mattermost configuration entry")
            continue
        key, revision = row.get("config_id"), row.get("revision")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
            print("Invalid Mattermost configuration ID")
            continue
        if key in seen or not isinstance(revision, str) or not revision.strip():
            configured.pop(key, None)
            print("Ambiguous or invalid Mattermost configuration")
        else:
            configured[key] = revision
        seen.add(key)
    return configured


def poll(jarvis, bearer, services, actions):
    endpoint = jarvis + "/api/v1/internal/mattermost"

    credentials = None
    client_lock = Lock()

    def service_token(credential_id):
        nonlocal credentials
        if not isinstance(credential_id, str) or not credential_id.strip():
            raise ValueError("Missing service credential ID")
        with client_lock:
            if credentials is None:
                url = os.environ["MONGO_URL"]
                if not url.strip():
                    raise ValueError("Missing MongoDB URL")
                client = MongoClient(url, timeoutMS=10000)
                credentials = client["jarvis"]["connector_credentials"]
        document = credentials.find_one({"_id": credential_id})
        if document is None:
            raise ValueError("Missing service credential")
        return open_credential("mattermost", credential_id, bearer, document)

    while True:
        try:
            configured = list_configs(endpoint, bearer)
        except Exception as error:
            print("Configuration discovery failed", type(error).__name__)
            configured = {}

        for key, service in list(services.items()):
            if configured.get(key) != service.revision or service.stop.is_set():
                service.stop.set()
                # Drain in-flight requests without blocking unrelated accounts.
                if not any(thread.is_alive() for thread in service.threads):
                    del services[key]
        for key, revision in configured.items():
            if key not in services:
                service = Service(endpoint, bearer, service_token, key, revision, actions)
                services[key] = service
                try:
                    service.start()
                except RuntimeError:
                    service.stop.set()
                    print("Mattermost polling thread unavailable")
        time.sleep(10)
