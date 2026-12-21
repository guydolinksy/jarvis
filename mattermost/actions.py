"""Native onboarding buttons. Only Mattermost receives the plaintext capabilities."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from secrets import token_urlsafe
from threading import Thread
from urllib.parse import urlsplit

from jarvis_common.mongo import MattermostAction
from pymongo import MongoClient

from transport import identifier, origin

PATH = "/api/mattermost/action"
LIFETIME = 86400


class Button(MattermostAction):
    instance: str
    account: str
    uid: str


def digest(token):
    return sha256(token.encode("ascii")).hexdigest()


def invitation(text, skills, channel, url):
    if not isinstance(skills, list):
        raise ValueError("Expected an ordered list of onboarding skills")
    if not isinstance(text, str) or not (text.strip() or skills):
        raise ValueError("Empty onboarding invitation")
    body = dict(channel_id=channel, message=text)
    if not skills:
        return body, []
    lines, buttons, pending = [], [], []
    for skill in skills:
        name, message = skill["name"], skill["message"]
        if not isinstance(name, str) or not name.strip() or not isinstance(message, str):
            raise ValueError("Invalid onboarding skill")
        lines.append("- " + name + " - " + " ".join(message.splitlines()))
        token = token_urlsafe(32)
        pending.append((digest(token), name))
        buttons.append(dict(id=f"skill{len(buttons)}", type="button", name=name,
                            integration=dict(url=url, context=dict(token=token))))
    body["message"] = (text.rstrip() + "\n\n" if text.strip() else "") + "\n".join(lines)
    body["props"] = dict(attachments=[dict(actions=buttons)])
    return body, pending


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
        config, routing = service.verify_action(action)
        if service.stop.is_set() or services.get(service.config_id) is not service:
            raise ValueError("Retired account")
        # Compare the complete binding again, with a fresh clock after network checks.
        now = datetime.now(timezone.utc)
        consumed = self.records.find_one_and_delete({
            **action, "created_at": {"$eq": action["created_at"],
                                     "$gt": now - timedelta(seconds=LIFETIME), "$lte": now}})
        if not consumed:
            raise ValueError("Expired or already consumed")
        service.reply(config, routing, consumed["skill_name"])


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != PATH:
            self.send_error(404)
            return
        try:
            self.connection.settimeout(10)
            length = int(self.headers.get("Content-Length", "0"))
            if (not 0 < length <= 65536 or self.headers.get("Transfer-Encoding")
                    or self.headers.get_content_type() != "application/json"):
                raise ValueError("Expected JSON")
            data = json.loads(self.rfile.read(length))
            self.server.actions.click(data, self.server.services)
        except (ValueError, TypeError, KeyError, RecursionError):
            self.send_error(400, "Invalid action")
            return
        except Exception as error:
            print("Action failed", type(error).__name__)
            self.send_error(503, "Action unavailable")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


def listen(services):
    actions = Actions()
    server = ThreadingHTTPServer(("0.0.0.0", int(os.getenv("MATTERMOST_ACTION_PORT", "8080"))), Callback)
    server.actions = actions
    server.services = services
    Thread(target=server.serve_forever, daemon=True).start()
    return actions
