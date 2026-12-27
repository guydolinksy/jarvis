"""Native onboarding buttons. Only Mattermost receives the plaintext capabilities."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
import re
from urllib.parse import urlsplit

from jarvis_common.mongo import MattermostAction
from pymongo import MongoClient

from skills.directory.scripts.directory import (
    IneligibleAccount, configuration, snapshot, verify_member,
)
from transport import identifier, origin

PATH = "/api/mattermost/action"
LIFETIME = 86400


class Button(MattermostAction):
    instance: str
    account: str
    uid: str


def digest(token):
    return sha256(token.encode("ascii")).hexdigest()


class Actions:
    def __init__(self):
        self.org = os.environ["ORG_ID"]
        self.url = os.environ["MATTERMOST_ACTION_URL"]
        if not self.org.strip() or urlsplit(origin(self.url)).path != PATH:
            raise ValueError("Invalid action configuration")
        client = MongoClient(os.environ["MONGODB_URI"], timeoutMS=10000, tz_aware=True)
        self.records = client[os.environ["MONGODB_DATABASE"]]["actions"]
        self.records.create_index("created_at", expireAfterSeconds=LIFETIME)

    def save(self, pending, service, config, recipient, post):
        if not pending:
            return
        uid, email = config["verified"][recipient]
        created = datetime.now(timezone.utc)
        self.records.insert_many([
            Button(_id=key, org_id=self.org, configuration=service.config_id,
                   instance=config["instance"], account=config["user_id"],
                   user_id=recipient, email=email, uid=uid, channel_id=post["channel_id"],
                   post_id=post["id"], skill_name=name, created_at=created)
            for key, name in pending
        ])

    def click(self, data, services):
        context = data["context"]
        if not isinstance(context, dict) or context.keys() != {"token"}:
            raise ValueError("Invalid context")
        token = context["token"]
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ValueError("Invalid token")
        query = dict(_id=digest(token), org_id=self.org, user_id=identifier(data["user_id"]),
                     channel_id=identifier(data["channel_id"]), post_id=identifier(data["post_id"]))
        action = self.records.find_one(query)
        if not action or action["created_at"] <= datetime.now(timezone.utc) - timedelta(seconds=LIFETIME):
            raise ValueError("Unavailable action")
        service = services.get(action["configuration"])
        if not service or service.stop.is_set():
            raise ValueError("Unavailable account")
        config, routing = verify_action(service, action)
        if service.stop.is_set() or services.get(service.config_id) is not service:
            raise ValueError("Retired account")
        # Compare the complete binding again, with a fresh clock after network checks.
        now = datetime.now(timezone.utc)
        consumed = self.records.find_one_and_delete({
            **action, "created_at": {"$eq": action["created_at"],
                                     "$gt": now - timedelta(seconds=LIFETIME), "$lte": now}})
        if not consumed:
            raise ValueError("Expired or already consumed")
        reply(service, config, routing, consumed["skill_name"])


def verify_action(service, action):
    config = configuration(service)
    sender, channel = action["user_id"], action["channel_id"]
    if (action["configuration"] != service.config_id or action["instance"] != config["instance"]
            or action["account"] != config["user_id"]
            or config["verified"].get(sender) != (action["uid"], action["email"])
            or verify_member(config, sender) != action["email"]):
        raise IneligibleAccount("Changed action binding")
    post = config["session"].post(action["post_id"])
    if (post["id"] != action["post_id"] or post["channel_id"] != channel
            or post["user_id"] != config["user_id"] or post["delete_at"] != 0):
        raise IneligibleAccount("Invalid onboarding post")
    members = snapshot(config, channel, "D")
    if members != sorted([config["user_id"], sender]):
        raise IneligibleAccount("Invalid action DM")
    routing = dict(instance=config["instance"], revision=config["revision"],
                   channel_type="D", channel_id=channel, members=members,
                   sender=sender, verified_email=action["email"])
    service("/channels", routing)
    return config, routing


def reply(service, config, routing, name):
    channel = routing["channel_id"]
    post = config["session"].publish(
        dict(channel_id=channel, message=name, props={"jarvis_skill": True}))
    if (post["channel_id"] != channel or post["user_id"] != config["user_id"]
            or post["message"] != name or post["delete_at"] != 0):
        raise ValueError("Unconfirmed skill reply")
    # Service posts are excluded by deliver(). Only this verified path attributes
    # a click to the peer. Use the native ID for backend deduplication.
    payload = dict(routing, text="Onboard skill " + name, message_id=identifier(post["id"]),
                   occurred_at=datetime.fromtimestamp(post["create_at"] / 1000, timezone.utc).isoformat())
    if service("/inbound", payload)["status"] not in ("accepted", "duplicate"):
        raise ValueError("Unconfirmed skill delivery")
