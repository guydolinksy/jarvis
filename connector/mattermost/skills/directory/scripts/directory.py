"""Service identity, directory synchronization and verified channel snapshots."""
from collections import Counter
import re
import time
from urllib.error import HTTPError
from urllib.parse import quote

from jarvis_common.codec import normalize_email

from transport import LOCAL_SITES, identifier, origin


class IneligibleAccount(ValueError):
    pass


def address(value):
    value = normalize_email(value)
    if (len(value) > 254
            or not re.fullmatch(r"[^@\s/\\\x00-\x1f\x7f]+@[^@\s/\\\x00-\x1f\x7f]+", value)):
        raise ValueError("Invalid directory address")
    return value


def profile(config, path):
    row = config["session"].user(path)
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
                or not updated["session"].same_token(config["session"])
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


def members(config, channel):
    """Reject partial or overlapping pages instead of trimming the audience."""
    users = set()
    page = 0
    while True:
        rows = config["session"].members(channel, page)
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
    info = config["session"].channel(channel)
    if info["id"] != channel or info["type"] != kind or not eligible_channel(info):
        return []
    users = members(config, channel)
    if config["user_id"] not in users or (kind == "D" and len(users) != 2):
        return []
    return users


def configuration(api, *, force=False):
    with api.account_lock:
        config = api("")
        base = origin(config["base_url"])
        if base != config["instance"]:
            raise ValueError("Wrong site")
        config["base_url"] = base
        if config.get("account_pending"):
            if config["revision"] != api.revision:
                raise ValueError("Pending edit belongs to a different worker revision")
            account = config["session"].account(pinned=True)
            username = account["username"]
            if account.get("delete_at") or not isinstance(username, str) or not username.strip():
                raise ValueError("Invalid pending account")
            api("/account", dict(revision=config["revision"], user_id=identifier(account["id"]),
                                  username=username), expected_status=204)
            refreshed = api("")
            # Confirmation replaces the settings hash and credential ID.
            # The new route revision is checked by /identities before use.
            site = origin(refreshed["base_url"])
            if (refreshed.get("account_pending") or site != refreshed["instance"]
                    or (site != base and not {site, base} <= LOCAL_SITES)
                    or not refreshed["session"].same_token(config["session"]) or not refreshed["revision"]):
                raise ValueError("Account configuration changed during resolution")
            config = refreshed
            force = True
        else:
            account = config["session"].account()
        if account["id"] != identifier(config["user_id"]) or account.get("delete_at"):
            raise ValueError("Wrong service account")
    return synchronize(api, config, force=force)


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
        refreshed = configuration(api, force=True)
        if (not refreshed["session"].same_token(config["session"])
                or any(refreshed[key] != config[key] for key in
                       ("instance", "base_url", "user_id", "credential_id"))):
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
    dm = config["session"].direct(service, recipient)
    channel = identifier(dm["id"])
    if dm["type"] != "D" or snapshot(config, channel, "D") != sorted([service, recipient]):
        raise ValueError("Unverified onboarding DM")
    verify_member(config, recipient)
    return config, recipient, channel
