"""One XMPP session per saved Jabber configuration."""
import asyncio
import ipaddress
import logging
import os
import re
import ssl
from contextlib import asynccontextmanager

import httpx
import uvicorn
from jarvis_common.personal import start_personal_server
from jarvis_common.sessions import service_credential_async
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from configuration import same_config, settings
from skills.directory.scripts.run import publish
from skills.inbound.scripts.run import Receiver
from skills.onboarding.scripts.run import Onboarding, onboarding
from skills.replies.scripts.run import replies
from skills.rooms.scripts.run import Rooms
from skills.send_message.scripts.run import send
from skills.service_message.scripts.run import Message, submit
from transport import bare, connect, disconnect, session_matches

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

CONFIG_HEADER = "X-Jarvis-Config-Id"
CONFIG_ID = re.compile(r"[0-9a-f]{32}")
workers = {}


class Worker:
    def __init__(self, config_id, revision):
        self.config_id = config_id
        self.revision = revision
        self.active = None
        self.rooms = None
        self.send_lock = asyncio.Lock()
        self.publish_lock = asyncio.Lock()
        self.bindings = {}
        self.task = asyncio.create_task(self.run())

    def current(self):
        return workers.get(self.config_id) is self

    async def run(self):
        async with client(self.config_id) as api:
            while True:
                try:
                    await session(self, api, await settings(api))
                except Exception:
                    print("Jabber session unavailable. Refreshing configuration.", flush=True)
                await asyncio.sleep(5)


async def session(worker, api, config):
    sender = bare(config["jid"])
    host = config["host"]
    if (len(host) > 253
            or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                       for label in host.split("."))):
        raise ValueError()

    password = await service_credential_async("jabber", config["credential_id"])
    if not isinstance(password, str) or not password:
        raise ValueError()
    xmpp, stopped = await connect(sender, password, host, config["xmpp_port"],
                                  config["xmpp_transport"], xmpp_tls)
    del password
    tasks = []
    rooms = None
    try:
        config = await publish(worker, api, xmpp, config)
        if stopped.is_set():
            return
        loop = asyncio.get_running_loop()
        published_at = loop.time()
        latest = config

        def can_reply():
            return (worker.current() and worker.active is not None
                    and worker.active[2] is xmpp and not stopped.is_set()
                    and session_matches(xmpp, sender, config["xmpp_transport"]))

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
        worker.rooms = rooms
        worker.active = (api, config, xmpp, stopped)
        tasks.append(asyncio.create_task(replies(receiver)))
        while True:
            remaining = published_at + latest["poll_interval_seconds"] - loop.time()
            done, _ = await asyncio.wait(tasks, timeout=max(0, min(15, remaining)),
                                         return_when=asyncio.FIRST_COMPLETED)
            if done:
                break
            latest = await settings(api)
            if not same_config(config, latest):
                break
            if loop.time() - published_at >= latest["poll_interval_seconds"]:
                latest = await publish(worker, api, xmpp, latest)
                if not same_config(config, latest) or latest["verified"] != config["verified"]:
                    break
                published_at = loop.time()
    finally:
        worker.active = None
        worker.rooms = None
        stopped.set()
        if rooms:
            rooms.stop()
        for task in tasks:
            task.cancel()
        await disconnect(xmpp)
        await asyncio.gather(*tasks, return_exceptions=True)


def client(config_id=None):
    headers = {CONFIG_HEADER: config_id} if config_id is not None else {}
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


@asynccontextmanager
async def lifespan(app):
    loop = asyncio.get_running_loop()

    def service_handler(payload):
        pending = asyncio.run_coroutine_threadsafe(send(workers, payload), loop)
        try:
            return pending.result(timeout=16)
        except TimeoutError:
            pending.cancel()
            return 502, {"error": "uncertain"}

    server = start_personal_server("jabber", service_handler=service_handler)
    supervisor = asyncio.create_task(supervise())
    try:
        yield
    finally:
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        supervisor.cancel()
        await asyncio.gather(supervisor, return_exceptions=True)


async def dispatch(request):
    ids = request.headers.getlist(CONFIG_HEADER)
    if ("origin" in request.headers or len(ids) != 1 or not CONFIG_ID.fullmatch(ids[0])
            or request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json"):
        return JSONResponse({"status": "failure"})
    worker = workers.get(ids[0])
    if worker is None:
        return JSONResponse({"status": "failure"})
    try:
        body = await request.body()
        if request.scope["path"] == "/message":
            message = Message.model_validate_json(body)
            result = await submit(worker, message.recipient, message.text, message.thread)
        else:
            result = await onboarding(worker, Onboarding.model_validate_json(body))
    except ValueError:
        result = {"status": "failure"}
    return JSONResponse(result)


app = Starlette(lifespan=lifespan, routes=[
    Route("/message", dispatch, methods=["POST"]),
    Route("/onboarding", dispatch, methods=["POST"]),
])
app.router.redirect_slashes = False


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, ws="none")
