import asyncio
import hmac
import ipaddress
import logging
import os
import re
import ssl
from functools import partial

import httpx
import uvicorn
from jarvis_common.connector_credentials import open_credential
from pymongo import AsyncMongoClient
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict
from starlette.responses import Response

from auth import InteractionRequired
from inbound import ROOT, post, receive
from web import Teams, mail, validate_region

logging.disable(logging.CRITICAL)


def validate_origin(value, scheme):
    if not isinstance(value, str):
        raise ValueError()
    match = re.fullmatch(
        scheme + r"://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::([0-9]{1,5}))?", value)
    if not match:
        raise ValueError()
    host, port = match.groups()
    if port and not 1 <= int(port) <= 65535:
        raise ValueError()
    if host.startswith("["):
        ipaddress.IPv6Address(host[1:-1])
    elif re.fullmatch(r"[0-9.]+", host):
        ipaddress.IPv4Address(host)
    elif len(host) > 253 or not all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
        for label in host.removesuffix(".").split(".")
    ):
        raise ValueError()


def jarvis_origin():
    scheme, sep, authority = os.environ["JARVIS_URL"].partition("://")
    scheme = scheme.lower()
    if not sep or scheme not in ("http", "https"):
        raise ValueError()
    value = scheme + sep + authority.removesuffix("/")
    validate_origin(value, scheme)
    return value


try:
    origin = jarvis_origin()
except (ValueError, KeyError):
    raise SystemExit("Expected an HTTP or HTTPS API origin") from None


def tls_context():
    context = ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
    if "JARVIS_CA_FILE" in os.environ:
        context.load_verify_locations(cafile=os.environ["JARVIS_CA_FILE"])
    return context


# Validate trust before starting the listener or the retrying session worker.
api_tls = tls_context()
if origin.startswith("https://") and os.getenv("SSL_CERT_FILE"):
    api_tls.load_verify_locations(cafile=os.environ["SSL_CERT_FILE"])

config_token = os.environ["TEAMS_CONFIG_TOKEN"]
mcp_token = os.environ["TEAMS_MCP_TOKEN"]
if (not all(len(t) >= 32 and t.isascii() and not re.search(r"\s", t)
            for t in (config_token, mcp_token)) or config_token == mcp_token):
    raise SystemExit("Expected an approved API origin and distinct service tokens")

mongo_url = os.environ["MONGO_URL"]
if not mongo_url.strip():
    raise SystemExit("Expected MONGO_URL")
mongo = AsyncMongoClient(mongo_url, timeoutMS=5000)

server = FastMCP("Teams", host="0.0.0.0", port=8000,
                 stateless_http=True, json_response=True, streamable_http_path="/mcp")
CONFIG_HEADER = "X-Jarvis-Config-Id"
workers = {}


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{32}", value))


def backend(config_id=None):
    headers = {"Authorization": "Bearer " + config_token}
    if config_id is not None:
        headers[CONFIG_HEADER] = config_id
    return httpx.AsyncClient(base_url=origin, verify=api_tls, trust_env=False, timeout=10,
                             headers=headers)


class Worker:
    def __init__(self, config_id, revision):
        self.config_id = config_id
        self.discovery_revision = revision
        self.changed = asyncio.Event()
        self.send_lock = asyncio.Lock()
        self.active = None
        self.task = asyncio.create_task(run_account(self))

    async def pause(self):
        try:
            await asyncio.wait_for(self.changed.wait(), timeout=15)
        except TimeoutError:
            pass
        self.changed.clear()


def configured_accounts(body):
    rows = body["configs"]
    if not isinstance(rows, list):
        raise ValueError
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not valid_id(row.get("config_id")):
            continue
        key, revision = row["config_id"], row.get("revision")
        # Reject all occurrences of a duplicate ID.
        result[key] = revision if key not in result and isinstance(revision, str) else None
    return {key: rev for key, rev in result.items() if rev}


async def retire(ids):
    tasks = []
    for key in ids:
        worker = workers.pop(key)
        worker.active = None
        worker.task.cancel()
        tasks.append(worker.task)
    await asyncio.gather(*tasks, return_exceptions=True)


async def supervise():
    try:
        async with backend() as api:
            while True:
                try:
                    response = await api.get(ROOT + "/configs")
                    accounts = configured_accounts(response.raise_for_status().json())
                except Exception:
                    # Existing workers still check their own scoped configuration.
                    print("Teams configuration discovery unavailable.", flush=True)
                else:
                    await retire([key for key, worker in workers.items()
                                  if key not in accounts or worker.task.done()])
                    for key, revision in accounts.items():
                        worker = workers.get(key)
                        if worker is None:
                            workers[key] = Worker(key, revision)
                        elif worker.discovery_revision != revision:
                            worker.discovery_revision = revision
                            worker.changed.set()
                await asyncio.sleep(15)
    finally:
        await retire(list(workers))


def identity(config):
    if (config["instance"] != "teams"
            or not config["revision"] or not config["credential_id"] or "password" in config
            or mail(config["username"]) != config["username"]):
        raise ValueError
    return config["username"], config["credential_id"], validate_region(config.get("region", "emea"))


def scoped(api, config):
    if config.get("config_id", api.headers[CONFIG_HEADER]) != api.headers[CONFIG_HEADER]:
        raise ValueError
    return config


async def settings(api):
    response = await api.get(ROOT)
    if response.status_code in (403, 404):
        return None
    return scoped(api, response.raise_for_status().json())


async def publish(api, web, config):
    username, _, region = identity(config)
    if web.region != region:
        raise ValueError
    people = {mail(p["email"]): p["uid"] for p in config["directory"]}
    if len(people) != len(config["directory"]) or len(set(people.values())) != len(people):
        raise ValueError
    matches = await web.resolve(list(people.keys() | {username}))
    if matches.pop(username, None) != web.owner:
        raise ValueError
    latest = await post(api, "identities", dict(
        revision=config["revision"], instance="teams", account=username,
        identities=[dict(uid=people[address], member_id=native) for address, native in matches.items()]))
    if identity(scoped(api, latest)) != identity(config) or latest["directory"] != config["directory"]:
        raise ValueError
    return latest, {native: address for address, native in matches.items()}


async def reply_walk_in(worker, session, channel, sender, email, text):
    api, web, account = session
    async with worker.send_lock:
        if worker.active is not session or workers.get(worker.config_id) is not worker:
            return
        if sender == web.owner or await web.peer(sender) != email:
            return
        chat = (await web.chats()).get(channel)
        if not chat or chat[:2] != ("D", sorted([web.owner, sender])):
            return
        latest = await settings(api)
        if not latest or identity(latest) != account:
            return
        # Authorization is for this inbound DM only. Never resolve a new destination.
        try:
            await web.send(channel, text)
        except InteractionRequired:
            raise
        except Exception:
            print("Teams walk-in reply unconfirmed. Skipping retry.", flush=True)


async def run_account(worker):
    blocked = None
    async with backend(worker.config_id) as api:
        while True:
            try:
                config = await settings(api)
                if config is None:
                    await worker.pause()
                    continue
                account = identity(config)
                if account == blocked:
                    await worker.pause()
                    continue
                username, credential, region = account
                document = await mongo.jarvis.connector_credentials.find_one({"_id": credential})
                async with httpx.AsyncClient(trust_env=False, timeout=20) as http:
                    web = Teams(http, region)
                    try:
                        password = open_credential("teams", credential, config_token, document)
                        del document
                        try:
                            await web.login(username, password)
                        except Exception:
                            # A lost response may follow a completed password submission.
                            raise InteractionRequired from None
                        finally:
                            del password
                        while True:
                            try:
                                config = await settings(api)
                                if config is None or identity(config) != account:
                                    break
                                async with worker.send_lock:
                                    config, verified = await publish(api, web, config)
                                    worker.active = (api, web, account)
                                reply = partial(reply_walk_in, worker, worker.active)
                                await receive(api, web, config, verified, reply)
                            except InteractionRequired:
                                raise
                            except Exception:
                                worker.active = None
                                print("Teams polling paused. Refreshing configuration.", flush=True)
                            await worker.pause()
                    except InteractionRequired:
                        blocked = account
                        print("Teams sign-in requires attention. Update credentials or restart after review.",
                              flush=True)
                    finally:
                        worker.active = None
            except Exception:
                print("Teams session unavailable. Refreshing configuration.", flush=True)
            await worker.pause()


class Unconfirmed(Exception):
    pass


async def submit(recipient, text, thread, expected=None):
    if not text.strip() or not thread.strip() or len(thread) > 1024 or len(text) > 100000:
        raise ValueError
    target = mail(recipient)
    # Bind to the worker selected at HTTP ingress, including across ID reuse.
    worker = server.get_context().request_context.request.scope["teams.worker"]
    async with worker.send_lock:
        current = worker.active
        if current is None or workers.get(worker.config_id) is not worker:
            raise ValueError
        api, web, account = current
        config = await settings(api)
        if (config is None or identity(config) != account or target not in config["allowed_recipients"]
                or target == account[0] or (expected and expected != ("teams", account[0]))):
            raise ValueError
        config, verified = await publish(api, web, config)
        native = (await web.resolve([target]))[target]
        if expected and verified.get(native) != target:
            raise ValueError
        channel = await web.direct(native)
        if (await web.chats())[channel][:2] != ("D", sorted([web.owner, native])):
            raise ValueError
        latest = await settings(api)
        if (workers.get(worker.config_id) is not worker or current is not worker.active
                or latest is None or identity(latest) != account or latest["revision"] != config["revision"]
                or target not in latest["allowed_recipients"] or latest["directory"] != config["directory"]):
            raise ValueError
        try:
            await web.send(channel, text)
        except Exception:
            raise Unconfirmed from None


@server.tool()
async def send_teams_message(recipient: str, text: str, thread: str = "onboarding") -> str:
    """Send once to an authorized email. A thread cannot select a chat."""
    try:
        await submit(recipient, text, thread)
    except Exception:
        raise RuntimeError("Teams send denied or unconfirmed. Do not retry.") from None
    return "Submitted to Teams. Delivery is unconfirmed."


class OnboardingSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    message: str


def onboarding_text(text: str, skills: list[OnboardingSkill]) -> str:
    lines = [text] if text.strip() else []
    for skill in skills:
        name = " ".join(skill.name.splitlines()).strip()
        message = " ".join(skill.message.splitlines()).strip()
        if not name or not message:
            raise ValueError
        lines.append(f"{name} - {message}")
    if not lines:
        raise ValueError
    return "\n".join(lines)


@server.tool()
async def send_onboarding_email(email: str, text: str, instance: str, account: str,
                                skills: list[OnboardingSkill]) -> str:
    """Send the cohort message and ordered skills to a verified direct recipient."""
    try:
        await submit(email, onboarding_text(text, skills), "onboarding", (instance, account))
    except Unconfirmed:
        raise RuntimeError("Teams submission unconfirmed. Do not retry.") from None
    except Exception:
        return "failure"
    return "success"


mcp_app = server.streamable_http_app()


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        worker = asyncio.create_task(supervise())
        try:
            return await mcp_app(scope, receive, send)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            await mongo.close()
    if scope["type"] == "http":
        headers = scope["headers"]
        auth = [v for k, v in headers if k == b"authorization"]
        if len(auth) != 1 or not hmac.compare_digest(auth[0], b"Bearer " + mcp_token.encode()):
            return await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
        if any(k == b"origin" for k, _ in headers):
            return await Response(status_code=403)(scope, receive, send)
        if scope["path"] != "/mcp":
            return await Response(status_code=404)(scope, receive, send)
        if scope["method"] != "POST":
            return await Response(status_code=405, headers={"Allow": "POST"})(scope, receive, send)
        ids = [v.decode("latin1") for k, v in headers if k.lower() == b"x-jarvis-config-id"]
        if len(ids) != 1 or not valid_id(ids[0]):
            return await Response(status_code=400)(scope, receive, send)
        worker = workers.get(ids[0])
        if worker is None:
            return await Response(status_code=403)(scope, receive, send)
        scope["teams.worker"] = worker
    await mcp_app(scope, receive, send)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, ws="none")
