"""Trusted Telegram workflow host and private HTTP entrypoint."""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime

import httpx
import uvicorn
from jarvis_common.personal import start_personal_server
from jarvis_common.sessions import service_credential_async
from starlette.responses import JSONResponse
from starlette.routing import Route, Router

from bot import Bot
from runtime import (CONFIG_HEADER, INSTANCE, ROOT, api_tls, backend, configured_accounts,
                     identity, poll_timeout, settings, valid_id, workers)
from skills.buttons.scripts.workflow import callback
from skills.delivery.scripts.workflow import assistant_send, claim_reply, message
from skills.inbound.scripts.workflow import inbound
from skills.onboarding.scripts.workflow import welcome

# HTTPX includes the full Bot API token in request URLs. Only emit fixed
# diagnostics below, never library traces, Telegram payloads or link secrets.
logging.disable(logging.CRITICAL)


class Worker:
    def __init__(self, config_id):
        self.config_id = config_id
        self.send_lock = asyncio.Lock()
        self.bot = None
        self.credential = None
        self.task = asyncio.create_task(run_account(self))


async def retire(ids):
    tasks = []
    for key in ids:
        worker = workers.pop(key)
        worker.bot = None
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
                    print("Telegram configuration discovery unavailable.", flush=True)
                else:
                    await retire([key for key, worker in workers.items()
                                  if key not in accounts or worker.task.done()])
                    for key in accounts:
                        if key not in workers:
                            workers[key] = Worker(key)
                await asyncio.sleep(15)
    finally:
        await retire(list(workers))


async def poll(worker, api, bot, account, username):
    while True:
        config = await settings(api)
        if identity(config) != account:
            return
        try:
            timeout = poll_timeout(config)
        except ValueError as exc:
            print(f"Telegram polling paused for {worker.config_id}. {exc}.", flush=True)
            await asyncio.sleep(5)
            continue
        since = datetime.fromisoformat(config["receive_since"])
        if since.tzinfo is None:
            raise ValueError
        previous = config["cursor"]
        offset = int(previous or 0)
        try:
            updates = await bot.updates(offset, timeout=timeout)
        except httpx.HTTPError:
            # A polling outage should not cancel an unrelated claimed send.
            print("Telegram long poll unavailable. Check token and exclusive polling.", flush=True)
            await asyncio.sleep(5)
            continue
        for update in updates:
            uid = update["update_id"]
            if type(uid) is not int or uid < offset:
                raise ValueError
            try:
                if "callback_query" in update:
                    await callback(worker, api, bot, config, update["callback_query"])
                else:
                    await inbound(worker, api, bot, config, update, username, since)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 409:
                    raise
                # Fetch the current revision and resume from the saved offset.
                await asyncio.sleep(1)
                break
            # Telegram acknowledges the batch on the NEXT getUpdates call.
            # Persist ignored updates as well, without tying progress to a user.
            offset = uid + 1
            response = await api.post(ROOT + "/cursor", json=dict(
                revision=config["revision"], instance=INSTANCE, previous=previous, cursor=str(offset)))
            if response.status_code == 409:
                await asyncio.sleep(1)
                break
            response.raise_for_status()
            previous = str(offset)


async def replies(worker, api, bot, account):
    while True:
        config = await settings(api)
        if identity(config) != account:
            return
        if not await claim_reply(worker, api, bot, config):
            await asyncio.sleep(2)


async def run_account(worker):
    async with backend(worker.config_id) as api, httpx.AsyncClient(
            verify=api_tls, trust_env=False, timeout=30) as http:
        while True:
            try:
                config = await settings(api)
                account = identity(config)
                credential = config["credential_id"]
                bot = Bot(http, await service_credential_async("telegram", credential), config["bot_id"])
                username = await bot.identify()
                worker.credential = credential
                worker.bot = bot
                tasks = [asyncio.create_task(poll(worker, api, bot, account, username)),
                         asyncio.create_task(replies(worker, api, bot, account))]
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    worker.bot = None
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
            except Exception:
                print("Telegram session unavailable. Refreshing configuration.", flush=True)
                await asyncio.sleep(5)


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


async def dispatch(request):
    ids = request.headers.getlist(CONFIG_HEADER)
    if "origin" in request.headers or len(ids) != 1 or not valid_id(ids[0]):
        return "failure"
    worker = workers.get(ids[0])
    if worker is None:
        return "failure"
    content_types = request.headers.getlist("content-type")
    if len(content_types) != 1 or content_types[0].split(";")[0].strip().lower() != "application/json":
        return "failure"
    payload = json.loads((await request.body()).decode("utf-8"), object_pairs_hook=unique_fields)
    if request.scope["path"] == "/onboarding":
        return await welcome(worker, payload)
    return await message(worker, payload)


async def service_send(request):
    try:
        status = await dispatch(request)
    except Exception:
        # Validation and lookup errors must not disclose payloads or credentials.
        status = "failure"
    return JSONResponse({"status": status})


@asynccontextmanager
async def lifespan(app):
    loop = asyncio.get_running_loop()

    def service_handler(payload):
        # The private listener runs in HTTP threads. Keep worker sessions on their loop.
        future = asyncio.run_coroutine_threadsafe(assistant_send(payload), loop)
        try:
            return future.result(timeout=8)
        except Exception:
            future.cancel()
            return 424, {"error": "freshness_unavailable"}

    listener = start_personal_server("telegram", service_handler=service_handler)
    supervisor = asyncio.create_task(supervise())
    try:
        yield
    finally:
        await asyncio.to_thread(listener.shutdown)
        listener.server_close()
        supervisor.cancel()
        await asyncio.gather(supervisor, return_exceptions=True)


app = Router(routes=[
    Route("/message", service_send, methods=["POST"]),
    Route("/onboarding", service_send, methods=["POST"]),
], redirect_slashes=False, lifespan=lifespan)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, ws="none")
