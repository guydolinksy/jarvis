"""Trusted Teams workflow host. Own HTTP ingress and per-account lifecycle."""
import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from functools import partial

import httpx
import uvicorn
from jarvis_common.personal import start_personal_server
from jarvis_common.sessions import service_credential_async
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, Router

from auth import InteractionRequired
from backend import CONFIG_HEADER, ROOT, backend, settings, valid_id
from skills.directory.scripts.directory import identity, publish
from skills.inbound.scripts.inbound import receive, reply_walk_in
from skills.onboarding.scripts.onboarding import invite
from skills.replies.scripts.replies import drain_replies
from skills.service.scripts.service import Unconfirmed, message
from web import CHAT, Teams

logging.disable(logging.CRITICAL)
workers = {}


def opt_in_channels():
    try:
        ids = json.loads(os.environ.get("REQUIRE_OPT_IN_CHANNELS", "[]"))
    except json.JSONDecodeError:
        raise SystemExit("REQUIRE_OPT_IN_CHANNELS must be a JSON array of Teams chat IDs") from None
    if not isinstance(ids, list) or not all(isinstance(v, str) and CHAT.fullmatch(v) for v in ids):
        raise SystemExit("REQUIRE_OPT_IN_CHANNELS must be a JSON array of Teams chat IDs")
    return frozenset(ids)


OPT_IN_CHANNELS = opt_in_channels()


class Worker:
    def __init__(self, config_id):
        self.config_id = config_id
        self.send_lock = asyncio.Lock()
        self.active = None
        self.task = asyncio.create_task(run_account(self))

    def registered(self):
        return workers.get(self.config_id) is self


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
                    for key in accounts:
                        if key not in workers:
                            workers[key] = Worker(key)
                await asyncio.sleep(15)
    finally:
        await retire(list(workers))


async def poll(worker, api, web, account):
    while True:
        try:
            config = await settings(api)
            if config is None or identity(config) != account:
                break
            async with worker.send_lock:
                config, verified = await publish(api, web, config)
                worker.active = (api, web, account)
            await drain_replies(worker, worker.active, config, verified)
            reply = partial(reply_walk_in, worker, worker.active)
            await receive(api, web, config, verified, reply, OPT_IN_CHANNELS)
        except InteractionRequired:
            raise
        except Exception:
            worker.active = None
            print("Teams polling paused. Refreshing configuration.", flush=True)
        await asyncio.sleep(15)


async def session_loop(worker, api, account):
    username, credential, region = account
    async with httpx.AsyncClient(trust_env=False, timeout=20) as http:
        web = Teams(http, region)
        password = await service_credential_async("teams", credential)
        try:
            await web.login(username, password)
        except Exception:
            # A lost response may follow a completed password submission.
            raise InteractionRequired from None
        finally:
            del password
        try:
            await poll(worker, api, web, account)
        finally:
            worker.active = None


async def run_account(worker):
    blocked = None
    async with backend(worker.config_id) as api:
        while True:
            try:
                config = await settings(api)
                if config is None:
                    await asyncio.sleep(15)
                    continue
                account = identity(config)
                if account == blocked:
                    await asyncio.sleep(15)
                    continue
                try:
                    await session_loop(worker, api, account)
                except InteractionRequired:
                    blocked = account
                    print("Teams sign-in requires attention. Update credentials or restart after review.",
                          flush=True)
            except Exception:
                print("Teams session unavailable. Refreshing configuration.", flush=True)
            await asyncio.sleep(15)


async def service_send(request: Request):
    ids = request.headers.getlist(CONFIG_HEADER)
    if ("origin" in request.headers or len(ids) != 1 or not valid_id(ids[0])
            or request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json"):
        return JSONResponse({"status": "failure"})
    worker = workers.get(ids[0])
    if worker is None:
        return JSONResponse({"status": "failure"})
    try:
        body = await request.body()
        if request.scope["path"] == "/message":
            await message(worker, body)
        else:
            receipt = await invite(worker, body)
            return JSONResponse({"status": "success", **receipt})
    except Unconfirmed:
        return JSONResponse({"status": "unconfirmed"})
    except Exception:
        return JSONResponse({"status": "failure"})
    return JSONResponse({"status": "success"})


@asynccontextmanager
async def lifespan(app):
    supervisor = asyncio.create_task(supervise())
    try:
        yield
    finally:
        supervisor.cancel()
        await asyncio.gather(supervisor, return_exceptions=True)


app = Router(routes=[
    Route("/message", service_send, methods=["POST"]),
    Route("/onboarding", service_send, methods=["POST"]),
], redirect_slashes=False, lifespan=lifespan)


if __name__ == "__main__":
    # Teams sessions belong to service accounts, so leave personal sends unsupported.
    personal = start_personal_server("teams")
    try:
        uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, ws="none")
    finally:
        personal.shutdown()
        personal.server_close()
