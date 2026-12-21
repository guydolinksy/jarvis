"""One XMPP session per saved Jabber configuration."""
import asyncio
import hmac
import ipaddress
import logging
import os
import re
import socket
import ssl
from contextlib import suppress
from dataclasses import dataclass

import httpx
import uvicorn
from jarvis_common.connector_credentials import open_credential
from pymongo import AsyncMongoClient
from mcp.server.fastmcp import Context, FastMCP
from slixmpp import ClientXMPP, JID
from starlette.responses import Response

from directory import NoDirectoryMatch, lookup, mail, resolve
from inbound import Receiver
from rooms import Rooms

# XMPP debug output may contain credentials and message bodies.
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
xmpp_tls = tls_context()
api_tls = tls_context()
if origin.startswith("https://") and os.getenv("SSL_CERT_FILE"):
    api_tls.load_verify_locations(cafile=os.environ["SSL_CERT_FILE"])

config_token = os.environ["JABBER_CONFIG_TOKEN"]
mcp_token = os.environ["JABBER_MCP_TOKEN"]
if (not all(len(t) >= 32 and t.isascii() and not re.search(r"\s", t)
            for t in (config_token, mcp_token)) or config_token == mcp_token):
    raise SystemExit("Expected an approved API origin and distinct service tokens")

mongo_url = os.environ["MONGO_URL"]
if not mongo_url.strip():
    raise SystemExit("Expected MONGO_URL")
mongo = AsyncMongoClient(mongo_url, timeoutMS=5000)

server = FastMCP("Jabber", host="0.0.0.0", port=8000,
                 stateless_http=True, json_response=True, streamable_http_path="/mcp")
CONFIG_HEADER = "X-Jarvis-Config-Id"
CONFIG_ID = re.compile(r"[0-9a-f]{32}")
workers = {}


class Worker:
    def __init__(self, config_id, revision):
        self.config_id = config_id
        self.revision = revision
        self.active = None
        self.send_lock = asyncio.Lock()
        self.publish_lock = asyncio.Lock()
        self.bindings = {}
        self.task = asyncio.create_task(self.run())

    async def run(self):
        async with client(self.config_id) as api:
            while True:
                try:
                    await session(self, api, await settings(api))
                except Exception:
                    print("Jabber session unavailable. Refreshing configuration.", flush=True)
                await asyncio.sleep(5)


def bare(value):
    if not isinstance(value, str) or "/" in value or value.strip() != value:
        raise ValueError()
    jid = JID(value)
    if not jid.user or not jid.domain or jid.resource:
        raise ValueError()
    return jid.bare


async def settings(api):
    response = await api.get("/api/v1/internal/jabber")
    response.raise_for_status()
    return await validate_settings(response.json())


async def validate_settings(config):
    if config.get("instance") != config["host"].lower():
        raise ValueError()
    if not config.get("revision"):
        raise ValueError()
    mode = config.setdefault("xmpp_transport", "starttls")
    port = config.setdefault("xmpp_port", 5222)
    if (mode not in ("starttls", "direct_tls", "plaintext")
            or type(port) is not int or not 1 <= port <= 65535):
        raise ValueError()
    search = config.get("search_jid") or ""
    if not isinstance(search, str):
        raise ValueError()
    search = search.lower()
    if search and JID(search).domain != search:
        raise ValueError()
    config["search_jid"] = search
    domains = config.get("muc_domains", [])
    if not isinstance(domains, list) or any(
        not isinstance(domain, str) or len(domain) > 253
        or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                   for label in domain.split("."))
        for domain in domains + ([search] if search else [])
    ):
        raise ValueError()
    config["muc_domains"] = frozenset(domain.lower() for domain in domains)
    credential_id = config.get("credential_id")
    if not isinstance(credential_id, str) or not credential_id.strip() or "password" in config:
        raise ValueError()
    document = await mongo.jarvis.connector_credentials.find_one({"_id": credential_id})
    if document is None:
        raise ValueError()
    password = open_credential("jabber", credential_id, config_token, document)
    if not isinstance(password, str) or not password:
        raise ValueError()
    config["password"] = password
    return config


def same_config(a, b):
    return all(a.get(k) == b.get(k) for k in ("revision", "directory", "jid", "host", "instance", "credential_id", "password",
                                               "allowed_senders", "muc_domains", "search_jid",
                                               "sender_since", "receive_since", "xmpp_transport", "xmpp_port"))


async def publish(worker, api, xmpp, config):
    async with worker.publish_lock:
        return await publish_snapshot(worker, api, xmpp, config)


async def publish_snapshot(worker, api, xmpp, config):
    account = bare(config["jid"])
    verified = await resolve(xmpp, config)
    proposed = {(config["instance"], jid): uid for jid, (uid, _) in verified.items()}
    if any(worker.bindings.get(key, uid) != uid for key, uid in proposed.items()):
        raise ValueError()
    response = await api.post("/api/v1/internal/jabber/identities", json={
        "revision": config["revision"], "instance": config["instance"], "account": account,
        "identities": [{"uid": uid, "member_id": jid}
                       for jid, (uid, _) in verified.items()],
    })
    latest = await validate_settings(response.raise_for_status().json())
    if any(config.get(k) != latest.get(k) for k in (
            "jid", "host", "instance", "credential_id", "password", "directory", "muc_domains", "search_jid",
            "xmpp_transport", "xmpp_port")):
        raise ValueError()
    worker.bindings.update(proposed)
    latest["verified"] = verified
    return latest


async def socket_host(host, port):
    if ("." not in host or not host.rsplit(".", 1)[1].isalpha()
            or host.lower().endswith((".localhost", ".localdomain", ".docker.internal"))
            or host.lower() in ("metadata.google.internal", "metadata.azure.internal")):
        raise ValueError()
    # Resolve once per session. Reject mixed answers and pass only a numeric
    # endpoint to the transport, leaving the XMPP service identity unchanged.
    answers = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = []
    for family, _, _, _, endpoint in answers:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise ValueError()
        address = ipaddress.ip_address(endpoint[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if (address.is_loopback or address.is_link_local or address.is_multicast
                or address.is_unspecified or address.is_reserved
                or str(address) in ("168.63.129.16", "100.100.100.200", "fd00:ec2::254")
                or (address.version == 4 and address.packed[0] == 0)):
            raise ValueError()
        addresses.append(str(address))
    if not addresses:
        raise ValueError()
    return addresses[0]


async def send_direct_reply(receiver, reply):
    sender = reply["sender"]
    target = reply["channel_id"]
    thread = reply["thread"]
    text = reply["text"]
    if (not all(isinstance(value, str) and value.strip() for value in
                (reply["id"], reply["message_id"], sender, target, text))
            or sender not in receiver.sender_since or sender == receiver.account
            or (thread is not None and (not isinstance(thread, str) or len(thread) > 1024))
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", text + (thread or ""))):
        raise ValueError()

    if (reply["channel_type"] != "D" or target != sender
            or JID(target).domain in receiver.config["muc_domains"]):
        raise ValueError()

    email = receiver.verified[sender][1]
    try:
        if await lookup(receiver.xmpp, receiver.config, email, report_empty=True) != sender:
            return "unknown"
    except NoDirectoryMatch:
        latest = await settings(receiver.api)
        if receiver.can_reply() and same_config(receiver.config, latest):
            return "unreachable"
        return "unknown"
    latest = await settings(receiver.api)
    if not same_config(receiver.config, latest) or not receiver.can_reply():
        raise ValueError()

    # One plain body, no rich content, mention references or follow-up chunks.
    if len(text) > 4000:
        text = text[:3999] + "…"
    message = receiver.xmpp.make_message(mto=target, mbody=text, mtype="chat")
    if thread:
        message["thread"] = thread
    return await receiver.submit_reply(message, target)


async def send_private(receiver, reply):
    if set(reply) - {"channel_id"} != {"kind", "id", "recipient", "email", "text"}:
        return "unknown"
    pinned = "channel_id" in reply
    peer = reply["recipient"]
    if pinned:
        # The pin is the only destination. Directory results can confirm it
        # but cannot select another JID or downgrade to onboarding delivery.
        target = reply["channel_id"]
        if not isinstance(target, str) or not target or peer not in (None, target):
            return "unknown"
        peer = target
    email = mail(reply["email"])
    text = reply["text"]
    if (not email or not isinstance(text, str) or not text.strip()
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", text)
            or (peer is not None and (bare(peer) != peer or peer == receiver.account
                                      or JID(peer).domain != receiver.domain
                                      or JID(peer).domain in receiver.config["muc_domains"]))):
        return "unknown"

    if peer is not None and any(
            (jid == peer) != (bound_email == email)
            for jid, (_, bound_email) in receiver.verified.items()):
        return "unknown"

    # Only an explicit zero-row directory result can signal a missing account.
    # An ambiguous match, unavailable search or changed binding cannot.
    try:
        address = await lookup(receiver.xmpp, receiver.config, email, report_empty=True)
    except NoDirectoryMatch:
        latest = await settings(receiver.api)
        if receiver.can_reply() and same_config(receiver.config, latest):
            return "unreachable"
        return "unknown"

    if (not address or (peer is not None and peer != address)
            or receiver.verified.get(address, (None, None))[1] != email):
        return "unknown"
    if pinned:
        if not await receiver.existing_dm(peer, None):
            return "unknown"
        address = peer
    latest = await settings(receiver.api)
    allowed = latest["allowed_recipients"]
    if (not same_config(receiver.config, latest) or not receiver.can_reply()
            or not isinstance(allowed, list) or address not in {bare(item) for item in allowed}):
        return "unknown"
    body = text if len(text) <= 4000 else text[:3999] + "…"
    message = receiver.xmpp.make_message(mto=address, mbody=body, mtype="chat")
    return await receiver.submit_reply(message, address)


async def verify_dm(receiver, reply):
    if set(reply) != {"kind", "id", "channel_id", "recipient", "email", "message_id"}:
        return "unknown"
    peer = reply["recipient"]
    email = mail(reply["email"])
    message_id = reply["message_id"]
    if (not email or reply["channel_id"] not in (None, peer) or bare(peer) != peer
            or peer == receiver.account or JID(peer).domain != receiver.domain
            or JID(peer).domain in receiver.config["muc_domains"]
            or (message_id is not None and not re.fullmatch(r"[0-9a-f]{64}", message_id))
            or any((jid == peer) != (bound_email == email)
                   for jid, (_, bound_email) in receiver.verified.items())):
        return "unknown"
    try:
        address = await lookup(receiver.xmpp, receiver.config, email, report_empty=True)
    except NoDirectoryMatch:
        status = "unreachable"
    else:
        if (address != peer or receiver.verified.get(peer, (None, None))[1] != email
                or not await receiver.existing_dm(peer, message_id)):
            return "unknown"
        status = "success"
    latest = await settings(receiver.api)
    if not receiver.can_reply() or not same_config(receiver.config, latest):
        return "unknown"
    if status == "success" and peer not in {bare(item) for item in latest["allowed_recipients"]}:
        return "unknown"
    return status


async def report_result(receiver, reply):
    job = reply["id"]
    if not isinstance(job, str) or not re.fullmatch(r"[A-Za-z0-9_:-]+", job):
        raise ValueError()
    try:
        if "kind" not in reply:
            status = await send_direct_reply(receiver, reply)
        elif reply["kind"] == "verify":
            status = await verify_dm(receiver, reply)
        elif reply["kind"] == "private":
            status = await send_private(receiver, reply)
        else:
            return
    except Exception:
        status = "unknown"
    payload = {"revision": receiver.revision, "status": status}
    if status == "chat_not_found":
        payload["status"] = "unreachable"
        if "kind" not in reply or "channel_id" in reply:
            payload["reason"] = "chat_not_found"
    if reply.get("kind") == "verify" and status == "success" and reply["channel_id"] is None:
        # A Cisco DM has exactly one channel per peer on this bound account.
        payload["channel_id"] = reply["recipient"]
    result = await receiver.api.post(f"/api/v1/internal/jabber/replies/{job}/result", json=payload)
    if result.status_code != 409:
        result.raise_for_status()
    return result.status_code


async def replies(receiver):
    delay = 1
    while receiver.can_reply():
        try:
            response = await receiver.api.post("/api/v1/internal/jabber/replies/claim",
                                               json={"revision": receiver.revision})
            if response.status_code == 409:
                return  # End the session and refresh its configuration.
            if response.status_code not in (200, 204):
                raise ValueError()
        except (httpx.HTTPError, ValueError):
            await asyncio.sleep(delay)
            delay = min(30, delay * 2)
            continue
        delay = 1
        if response.status_code == 204:
            await asyncio.sleep(1)
            continue
        # Claim consumes the item. No delivery failure may replay it.
        try:
            reply = response.json()
            if await report_result(receiver, reply) == 409:
                return
        except Exception:
            print("Jabber reply rejected or unconfirmed. No retry.", flush=True)


async def session(worker, api, config):
    sender = bare(config["jid"])
    host = config["host"]
    password = config["password"]
    if (not isinstance(password, str) or not password or len(host) > 253
            or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                       for label in host.split("."))):
        raise ValueError()

    mode = config["xmpp_transport"]
    plaintext = mode == "plaintext"
    xmpp = ClientXMPP(sender, password, plugin_config={
        "feature_mechanisms": {
            "unencrypted_scram": plaintext, "unencrypted_plain": plaintext,
            "unencrypted_digest": plaintext, "unencrypted_cram": plaintext,
        }
    })
    if not plaintext:
        xmpp.ssl_context = xmpp_tls
    xmpp.auto_authorize = False
    xmpp.auto_subscribe = False
    xmpp.enable_plaintext = plaintext
    xmpp.enable_direct_tls = mode == "direct_tls"
    xmpp.enable_starttls = mode == "starttls"
    ready = asyncio.get_running_loop().create_future()

    stopped = asyncio.Event()
    tasks = []
    rooms = None
    xmpp.register_plugin("xep_0313")

    def finish(success):
        if not success:
            stopped.set()
        if not ready.done():
            ready.set_result(success)

    xmpp.add_event_handler("session_start", lambda _: finish(True))
    for event in ("failed_auth", "connection_failed", "disconnected"):
        xmpp.add_event_handler(event, lambda _: finish(False))
    try:
        async with asyncio.timeout(30):
            endpoint = await socket_host(host, config["xmpp_port"])
            xmpp.connect(endpoint, config["xmpp_port"])
            if not await ready or stopped.is_set() or not session_matches(xmpp, sender, config):
                raise ConnectionError()
        config = await publish(worker, api, xmpp, config)
        if stopped.is_set():
            return
        refresh = asyncio.get_running_loop().time() + 60

        def can_reply():
            return (workers.get(worker.config_id) is worker and worker.active is not None
                    and worker.active[2] is xmpp and not stopped.is_set()
                    and session_matches(xmpp, sender, config))

        receiver = Receiver(api, config, sender, xmpp, can_reply)
        xmpp.add_event_handler("message", receiver.receive)
        if config["muc_domains"]:
            rooms = Rooms(receiver, config)

        tasks.append(asyncio.create_task(stopped.wait()))
        tasks.append(asyncio.create_task(receiver.run()))
        tasks.append(asyncio.create_task(receiver.overflow.wait()))
        if rooms:
            tasks.append(asyncio.create_task(rooms.run()))
        xmpp.send_presence()
        worker.active = (api, config, xmpp, stopped)
        tasks.append(asyncio.create_task(replies(receiver)))
        while True:
            done, _ = await asyncio.wait(tasks, timeout=15, return_when=asyncio.FIRST_COMPLETED)
            if done:
                break
            latest = await settings(api)
            if not same_config(config, latest):
                break
            if asyncio.get_running_loop().time() >= refresh:
                latest = await publish(worker, api, xmpp, latest)
                if not same_config(config, latest) or latest["verified"] != config["verified"]:
                    break
                refresh = asyncio.get_running_loop().time() + 60
    finally:
        worker.active = None
        stopped.set()
        if rooms:
            rooms.stop()
        for task in tasks:
            task.cancel()
        xmpp.cancel_connection_attempt()
        if xmpp.transport:
            with suppress(Exception):
                await asyncio.wait_for(xmpp.disconnect(wait=2), timeout=3)
            if xmpp.transport:
                xmpp.abort()
        await asyncio.gather(*tasks, return_exceptions=True)


def session_matches(xmpp, sender, config):
    if not xmpp.transport or xmpp.boundjid.bare != sender:
        return False
    encrypted = xmpp.transport.get_extra_info("ssl_object") is not None
    return encrypted == (config["xmpp_transport"] != "plaintext")


def client(config_id=None):
    headers = {"Authorization": "Bearer " + config_token}
    if config_id is not None:
        headers[CONFIG_HEADER] = config_id
    return httpx.AsyncClient(base_url=origin, verify=api_tls, trust_env=False,
                             follow_redirects=False, timeout=10, headers=headers)


async def configured_accounts(api):
    response = await api.get("/api/v1/internal/jabber/configs")
    entries = response.raise_for_status().json()["configs"]
    desired = {}
    for entry in entries:
        key, revision = entry["config_id"], entry["revision"]
        if (not CONFIG_ID.fullmatch(key) or key in desired
                or not isinstance(revision, str) or not revision):
            raise ValueError()
        desired[key] = revision
    return desired


async def reconcile(desired):
    retiring = []
    for key, worker in list(workers.items()):
        if desired.get(key) != worker.revision or worker.task.done():
            del workers[key]
            worker.task.cancel()
            retiring.append(worker.task)
    # Disconnect an old account before starting its replacement.
    await asyncio.gather(*retiring, return_exceptions=True)
    for key, revision in desired.items():
        if key not in workers:
            workers[key] = Worker(key, revision)


async def supervise():
    try:
        async with client() as api:
            while True:
                try:
                    desired = await configured_accounts(api)
                except Exception:
                    print("Jabber configuration list unavailable.", flush=True)
                    desired = {}
                await reconcile(desired)
                await asyncio.sleep(15)
    finally:
        await reconcile({})


@server.tool()
async def send_jabber_message(ctx: Context, recipient: str, text: str, thread: str = "onboarding") -> str:
    """Send one explicit message to an allowed bare address. Never retry."""
    return await submit(ctx, recipient, text, thread)


@dataclass
class OnboardingSkill:
    name: str
    message: str


@server.tool()
async def send_onboarding_email(ctx: Context, email: str, text: str, skills: list[OnboardingSkill],
                                instance: str, account: str) -> str:
    """Submit one backend-authorized invitation to a matched directory recipient."""
    lines = [text] if text.strip() else []
    for skill in skills:
        name = " ".join(skill.name.splitlines()).strip()
        message = " ".join(skill.message.splitlines()).strip()
        if not name or not message:
            return "failure"
        lines.append(f"{name} - {message}")
    if not lines:
        return "failure"
    return await submit(ctx, None, "\n".join(lines), "onboarding", email, instance, account)


async def submit(ctx, recipient, text, thread, email=None, instance=None, account=None):
    try:
        if (not text.strip() or not thread.strip() or len(thread) > 1024
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text + thread)):
            raise ValueError()
        worker = ctx.request_context.request.scope["jabber_worker"]
        async with worker.send_lock:
            current = worker.active
            if not current:
                raise ConnectionError()
            api, config, xmpp, stopped = current
            latest = await settings(api)
            sender = bare(latest["jid"])
            # A newly discovered user can arrive before the next periodic refresh.
            expected = config
            if recipient is None:
                expected = dict(config, directory=latest["directory"])
                if not same_config(expected, latest):
                    raise ValueError()
                target = mail(email)
                if not target or account != sender or instance != latest["instance"]:
                    raise ValueError()
                verified = config["verified"]
                if latest["directory"] != config["directory"]:
                    latest = await publish(worker, api, xmpp, latest)
                    expected = latest
                    verified = latest["verified"]
                address = await lookup(xmpp, latest, target)
                if not address or verified.get(address, (None, None))[1] != target:
                    raise ValueError()
                latest = await settings(api)
            else:
                address = bare(recipient)
            allowed = latest["allowed_recipients"]
            if (JID(address).domain in latest["muc_domains"] or current is not worker.active
                    or workers.get(worker.config_id) is not worker
                    or stopped.is_set() or not same_config(expected, latest)
                    or not session_matches(xmpp, sender, config) or not isinstance(allowed, list)
                    or address == sender or address not in {bare(item) for item in allowed}):
                raise ValueError()
            message = xmpp.make_message(mto=address, mbody=text, mtype="chat")
            message["thread"] = thread
            message.send()
            if recipient is None:
                return "success"
    except Exception:
        if recipient is None:
            return "failure"
        raise RuntimeError("Jabber send denied or unconfirmed. Do not retry.") from None
    return "Submitted to Jabber. Delivery is unconfirmed."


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
        ids = [v for k, v in headers if k.lower() == b"x-jarvis-config-id"]
        if len(ids) != 1 or not re.fullmatch(rb"[0-9a-f]{32}", ids[0]):
            return await Response(status_code=400)(scope, receive, send)
        worker = workers.get(ids[0].decode("ascii"))
        if worker is None:
            return await Response(status_code=404)(scope, receive, send)
        scope["jabber_worker"] = worker
    await mcp_app(scope, receive, send)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, ws="none")
