"""One dedicated XMPP session for MCP sends and direct and invited room messages."""
import asyncio
import hmac
import ipaddress
import logging
import os
import re
import ssl
from contextlib import suppress

import httpx
import uvicorn
from mcp.server.fastmcp import FastMCP
from slixmpp import ClientXMPP, JID
from starlette.responses import Response

from directory import lookup, mail, resolve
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

config_token = os.environ["JABBER_CONFIG_TOKEN"]
mcp_token = os.environ["JABBER_MCP_TOKEN"]
if (not all(len(t) >= 32 and t.isascii() and not re.search(r"\s", t)
            for t in (config_token, mcp_token)) or config_token == mcp_token):
    raise SystemExit("Expected an approved API origin and distinct service tokens")

server = FastMCP("Jabber", host="0.0.0.0", port=8000,
                 stateless_http=True, json_response=True, streamable_http_path="/mcp")
send_lock = asyncio.Lock()


def bare(value):
    if not isinstance(value, str) or "/" in value or value.strip() != value:
        raise ValueError()
    jid = JID(value)
    if not jid.user or not jid.domain or jid.resource:
        raise ValueError()
    return jid.bare


active = None


async def settings(api):
    response = await api.get("/api/v1/internal/jabber")
    response.raise_for_status()
    return validate_settings(response.json())


def validate_settings(config):
    if config.get("instance") != config["host"].lower():
        raise ValueError()
    if config.get("enabled") is not True or not config.get("revision"):
        raise ValueError()
    mode = config.setdefault("xmpp_transport", "starttls")
    port = config.setdefault("xmpp_port", 5222)
    if (mode not in ("starttls", "direct_tls", "plaintext")
            or type(port) is not int or not 1 <= port <= 65535):
        raise ValueError()
    domains = config.get("muc_domains", [])
    if not isinstance(domains, list) or any(
        not isinstance(domain, str) or len(domain) > 253
        or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                   for label in domain.split("."))
        for domain in domains
    ):
        raise ValueError()
    config["muc_domains"] = frozenset(domain.lower() for domain in domains)
    return config


def same_config(a, b):
    return all(a.get(k) == b.get(k) for k in ("revision", "directory", "jid", "host", "instance", "password",
                                               "receive_enabled", "allowed_senders", "muc_domains",
                                               "sender_since", "receive_since", "xmpp_transport", "xmpp_port"))


async def publish(api, xmpp, config):
    account = bare(config["jid"])
    verified = await resolve(xmpp, config)
    response = await api.post("/api/v1/internal/jabber/identities", json={
        "revision": config["revision"], "instance": config["instance"], "account": account,
        "identities": [{"uid": uid, "member_id": jid}
                       for jid, (uid, _) in verified.items()],
    })
    latest = validate_settings(response.raise_for_status().json())
    if any(config.get(k) != latest.get(k) for k in (
            "jid", "host", "instance", "password", "directory", "muc_domains",
            "xmpp_transport", "xmpp_port")):
        raise ValueError()
    latest["verified"] = verified
    return latest


async def session(api, config):
    global active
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
        xmpp.ssl_context = ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
    xmpp.auto_authorize = False
    xmpp.auto_subscribe = False
    xmpp.enable_plaintext = plaintext
    xmpp.enable_direct_tls = mode == "direct_tls"
    xmpp.enable_starttls = mode == "starttls"
    ready = asyncio.get_running_loop().create_future()

    stopped = asyncio.Event()
    tasks = []
    receiver = None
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
            xmpp.connect(host, config["xmpp_port"])
            if not await ready or stopped.is_set() or not session_matches(xmpp, sender, config):
                raise ConnectionError()
        config = await publish(api, xmpp, config)
        if stopped.is_set():
            return
        refresh = asyncio.get_running_loop().time() + 60
        if config.get("receive_enabled") is True and (config.get("allowed_senders") or config["muc_domains"]):
            receiver = Receiver(api, config, sender, xmpp)
            if receiver.allowed:
                xmpp.add_event_handler("message", receiver.receive)
            if config["muc_domains"]:
                rooms = Rooms(receiver, config)

        tasks.append(asyncio.create_task(stopped.wait()))
        if receiver and receiver.allowed:
            tasks.append(asyncio.create_task(receiver.run()))
            tasks.append(asyncio.create_task(receiver.overflow.wait()))
        if rooms:
            tasks.append(asyncio.create_task(rooms.run()))
        if receiver:
            xmpp.send_presence()
        active = (api, config, xmpp, stopped)
        while True:
            done, _ = await asyncio.wait(tasks, timeout=15, return_when=asyncio.FIRST_COMPLETED)
            if done:
                break
            latest = await settings(api)
            if not same_config(config, latest):
                break
            if asyncio.get_running_loop().time() >= refresh:
                latest = await publish(api, xmpp, latest)
                if not same_config(config, latest) or latest["verified"] != config["verified"]:
                    break
                refresh = asyncio.get_running_loop().time() + 60
    finally:
        active = None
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


async def supervise():
    tls = True if origin.startswith("http://") else ssl.create_default_context(cafile=os.getenv("SSL_CERT_FILE") or None)
    async with httpx.AsyncClient(
        base_url=origin, verify=tls, trust_env=False, follow_redirects=False, timeout=10,
        headers={"Authorization": "Bearer " + config_token},
    ) as api:
        while True:
            try:
                await session(api, await settings(api))
            except Exception:
                print("Jabber session unavailable. Refreshing configuration.", flush=True)
            await asyncio.sleep(5)


@server.tool()
async def send_jabber_message(recipient: str, text: str, thread: str = "onboarding") -> str:
    """Send one explicit message to an allowed bare address. Never retry."""
    return await submit(recipient, text, thread)


@server.tool()
async def send_onboarding_email(email: str, text: str, instance: str, account: str) -> str:
    """Submit one backend-authorized invitation to a verified directory recipient."""
    return await submit(None, text, "onboarding", email, instance, account)


async def submit(recipient, text, thread, email=None, instance=None, account=None):
    try:
        if (not text.strip() or not thread.strip() or len(thread) > 1024
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text + thread)):
            raise ValueError()
        async with send_lock:
            current = active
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
                    verified = await resolve(xmpp, latest)
                address = await lookup(xmpp, latest, target)
                if not address or verified.get(address, (None, None))[1] != target:
                    raise ValueError()
                latest = await settings(api)
            else:
                address = bare(recipient)
            allowed = latest["allowed_recipients"]
            if (JID(address).domain in latest["muc_domains"] or current is not active
                    or stopped.is_set() or not same_config(expected, latest)
                    or not session_matches(xmpp, sender, config) or not isinstance(allowed, list)
                    or address == sender or address not in {bare(item) for item in allowed}):
                raise ValueError()
            message = xmpp.make_message(mto=address, mbody=text, mtype="chat")
            message["thread"] = thread
            message.send()
    except Exception:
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
    await mcp_app(scope, receive, send)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, ws="none")
