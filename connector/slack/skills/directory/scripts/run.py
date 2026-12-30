import asyncio
import re
import time
from collections import Counter

from access import log_contract_error, mailbox
from adapter.web import InvalidJob, digest, pages


async def directory(slack, cfg):
    """Build a one-pass workspace snapshot, excluding ambiguous mailboxes in both directions."""
    seen = set()
    owners = {}
    eligible = {}
    async for user in pages(slack, "users.list", "members", team_id=cfg["team_id"]):
        member = user["id"]
        if member in seen:
            raise InvalidJob
        seen.add(member)
        email = mailbox((user.get("profile") or {}).get("email"))
        if not email or user.get("deleted") is True:
            continue
        owners[email] = member if email not in owners else None
        if (user.get("team_id") == cfg["team_id"] and member != cfg["user_id"]
                and re.fullmatch(r"[UW][A-Z0-9]{1,63}", member)
                and user.get("deleted") is False and user.get("is_bot") is False
                and not user.get("is_app_user") and not user.get("is_stranger")
                and not user.get("is_invited_user")):
            eligible[member] = email
    return {member: email for member, email in eligible.items() if owners[email] == member}


class Directory:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.welcome_lock = asyncio.Lock()
        self.scope = None
        self.expires = 0
        self.members = {}
        self.matched = {}

    async def resolve(self, be, slack, cfg, check_session, *, fresh=False):
        async with self.lock:
            scope = (cfg["instance"], cfg["user_id"], cfg["revision"], digest(cfg["directory"]))
            if not fresh and self.scope == scope and time.monotonic() < self.expires:
                return cfg, self.members, self.matched
            members = await directory(slack, cfg)
            by_email = {email: member for member, email in members.items()}
            identities = []
            people = [(person["uid"], mailbox(person["email"])) for person in cfg["directory"]]
            addresses = Counter(email for _, email in people)
            uids = Counter(uid for uid, _ in people)
            for uid, email in people:
                member = by_email.get(email)
                if member and addresses[email] == 1 and uids[uid] == 1:
                    identities.append(dict(uid=uid, member_id=member))
            response = await be.post("slack/identities", json=dict(
                revision=cfg["revision"], instance=cfg["instance"], account=cfg["user_id"],
                identities=identities))
            log_contract_error(response)
            response.raise_for_status()
            updated = response.json()
            await check_session(updated)
            if (updated["instance"] != cfg["instance"] or updated["team_id"] != cfg["team_id"]
                    or updated["user_id"] != cfg["user_id"]
                    or updated["directory"] != cfg["directory"]):
                raise InvalidJob
            self.scope = (*scope[:2], updated["revision"], scope[3])
            self.members = members
            self.expires = time.monotonic() + 60
            self.matched = {item["member_id"]: members[item["member_id"]] for item in identities}
            return updated, members, self.matched
