"""Trusted Slack workflow host. Own account lifetimes, grants and worker leases."""
import asyncio
import ipaddress
import logging
import os
import re
import ssl
from functools import cache
from urllib.parse import quote, urlsplit

import httpx
from jarvis_common.personal import start_personal_server
from jarvis_common.sessions import claim_credentials, service_credential_async

from access import log_contract_error, personal_account
from adapter.socket_mode import SocketPool
from adapter.web import InvalidJob, client, digest, slack_get
from skills.actions.scripts.run import handle_click
from skills.collection.scripts.run import mine
from skills.directory.scripts.run import Directory
from skills.inbound.scripts.run import direct_messages, groups, opt_in_channels
from skills.onboarding.scripts.run import onboarding
from skills.personal.scripts.run import FORBIDDEN, UNAVAILABLE, UNCERTAIN, send_checked
from skills.replies.scripts.run import replies

logging.disable(logging.CRITICAL)


class LostLease(Exception):
    """The worker must stop without finalizing."""


async def post(be, path, body):
    response = await be.post(path, json=body)
    log_contract_error(response)
    if response.status_code == 409:
        if path == "claim":
            print("Slack collection claim rejected by backend", flush=True)
            raise InvalidJob
        raise LostLease
    if response.status_code == 204:
        return None
    if path == "claim" and response.status_code == 200:
        return response.json()
    if response.status_code in (400, 401, 403, 404, 422):
        raise InvalidJob
    raise RuntimeError("Worker API unavailable")


@cache
def tls_context():
    context = ssl.create_default_context()
    ca_file = os.getenv("JARVIS_CA_FILE")
    if ca_file is not None:
        context.load_verify_locations(cafile=ca_file)
    return context


def poll_interval(cfg):
    if not isinstance(cfg, dict) or "poll_interval_seconds" not in cfg:
        print("Slack configuration missing poll_interval_seconds", flush=True)
        raise InvalidJob
    seconds = cfg["poll_interval_seconds"]
    if type(seconds) is not int or not 1 <= seconds <= 120:
        print("Invalid Slack poll_interval_seconds, expected an integer from 1 to 120", flush=True)
        raise InvalidJob
    return seconds


async def service_tokens(cfg):
    # Validate both the initial configuration and identity publication response.
    poll_interval(cfg)
    if "token" in cfg or "app_token" in cfg:
        raise InvalidJob
    bot_id, app_id = cfg["credential_id"], cfg["app_credential_id"]
    bot, app = await asyncio.gather(
        service_credential_async("slack", bot_id),
        service_credential_async("slack", app_id),
    )
    if not re.fullmatch(r"xoxb-[!-~]+", bot) or not re.fullmatch(r"xapp-[!-~]+", app):
        raise InvalidJob
    return bot, app


def session_check(bot, app):
    # Identity publication returns a fresh pair of grants, even for unchanged tokens.
    expected = digest((bot, app))

    async def check(updated):
        if digest(await service_tokens(updated)) != expected:
            raise InvalidJob

    return check


async def explicit_send(base_url, job, sender):
    if job["as"] != sender or not re.fullmatch(r"[0-9a-f]{32}", job["config_id"]):
        return FORBIDDEN
    outcome = UNAVAILABLE
    try:
        cfg = None
        if sender == "me":
            if (job["allow_send"] is not True
                    or job["config"]["config_id"] != job["config_id"]):
                return FORBIDDEN
            token = job["credentials"]["token"]
            team, user, channels = personal_account(job["config"], token)
            if job["channel"] not in channels:
                return FORBIDDEN
        else:
            # Match the service poller's scoped credential/session lifecycle.
            async with backend_client(base_url, config_id=job["config_id"]) as be:
                response = await be.get("slack")
                if response.status_code in (401, 403, 404):
                    return FORBIDDEN
                cfg = response.raise_for_status().json()
            token, _ = await service_tokens(cfg)
            team, user = cfg["team_id"], cfg["user_id"]
            if (team != cfg["instance"] or not re.fullmatch(r"T[A-Z0-9]+", team)
                    or not re.fullmatch(r"[UW][A-Z0-9]+", user)):
                return FORBIDDEN
        async with client(token, tls_context()) as slack:
            outcome = await send_checked(slack, team, user, job, service=cfg)
    except (InvalidJob, KeyError, TypeError):
        return FORBIDDEN
    except Exception:
        # Preserve the result if closing the transport fails after a write.
        return outcome
    return outcome


def send_handler(loop, base_url, sender):
    def handle(job):
        try:
            future = asyncio.run_coroutine_threadsafe(explicit_send(base_url, job, sender), loop)
            return future.result()
        except Exception:
            return UNCERTAIN

    return handle


async def run_job(be, job):
    prefix = quote(job["job_id"], safe="") + "/"

    async def update(action, **body):
        await post(be, prefix + action, dict(body, lease=job["lease"]))

    async def heartbeat():
        while True:
            await asyncio.sleep(60)
            await update("heartbeat")

    async def process_claim():
        cfg = job.get("config")
        if not isinstance(cfg, dict) or "config_id" not in cfg:
            print("Slack collection claim missing config.config_id", flush=True)
            raise InvalidJob
        if not isinstance(cfg["config_id"], str) or not re.fullmatch(r"[0-9a-f]{32}", cfg["config_id"]):
            print("Invalid Slack collection config.config_id", flush=True)
            raise InvalidJob
        credentials = await asyncio.to_thread(claim_credentials, "slack", job)
        token = credentials["token"]
        account = personal_account(cfg, token)
        async with client(token, tls_context()) as slack:
            await mine(slack, account, job, update)

    work = asyncio.create_task(process_claim())
    renew = asyncio.create_task(heartbeat())
    try:
        await asyncio.wait([work, renew], return_when=asyncio.FIRST_COMPLETED)
        if renew.done():
            await renew
        success = retryable = False
        try:
            await work
            success = True
        except LostLease:
            return
        except (InvalidJob, KeyError, TypeError, AttributeError):
            pass
        except Exception:
            retryable = True
        await update("finish", success=success, retryable=retryable)
    finally:
        for task in (work, renew):
            task.cancel()
        await asyncio.gather(work, renew, return_exceptions=True)


async def socket_account(be, pool, route, queue):
    current = None
    try:
        while True:
            try:
                cfg = (await be.get("slack")).raise_for_status().json()
                token = (await service_tokens(cfg))[1]
            except Exception:
                token = None
                print("Slack Socket Mode configuration unavailable", flush=True)
            if current != token:
                if current:
                    await pool.remove(route)
                current = token
                if token:
                    pool.register(route, token, queue)
            await asyncio.sleep(15)
    finally:
        if current and route in pool.routes:
            await pool.remove(route)


async def socket_actions(be, resolver, route, queue):
    while True:
        app, fingerprint, payload = await queue.get()
        try:
            async with asyncio.timeout(240), resolver.welcome_lock:
                cfg = (await be.get("slack")).raise_for_status().json()
                bot, app_token = await service_tokens(cfg)
                if digest(app_token) != fingerprint or cfg["team_id"] != cfg["instance"]:
                    raise InvalidJob
                async with client(bot, tls_context()) as slack:
                    await handle_click(be, resolver, route, app, payload, cfg, slack,
                                       session_check(bot, app_token))
        except Exception:
            print("Slack onboarding action or button update unavailable", flush=True)


FIXED_DELAYS = {"replies": 10, "membership": 90, "identities": 60, "outbound": 30}


async def service_sync(be, mode, cache, resolver):
    response = await be.get("slack")
    log_contract_error(response)
    response.raise_for_status()
    cfg = response.json()
    token, app_token = await service_tokens(cfg)
    team, service = cfg["team_id"], cfg["user_id"]
    if not (team == cfg["instance"] and re.fullmatch(r"T[A-Z0-9]+", team)
            and re.fullmatch(r"[UW][A-Z0-9]+", service)):
        raise InvalidJob
    async with client(token, tls_context()) as slack:
        identity = await slack_get(slack, "auth.test")
        if identity["team_id"] != team or identity["user_id"] != service:
            raise InvalidJob
        cfg, eligible, matched = await resolver.resolve(be, slack, cfg, session_check(token, app_token))
        cfg["_eligible"] = eligible
        cfg["_matched"] = matched
        if mode == "identities":
            return FIXED_DELAYS[mode]
        if mode == "replies":
            await replies(be, slack, cfg)
        elif mode == "outbound":
            async with resolver.welcome_lock:
                await onboarding(be, slack, cfg)
        elif mode == "direct":
            await direct_messages(be, slack, cfg)
        else:
            known = cache.setdefault((team, service), set())
            known.update(cfg["group_channels"])
            await groups(be, slack, cfg, known, mode == "history")
        if mode in FIXED_DELAYS:
            return FIXED_DELAYS[mode]
        # Identity publication can return a newer setting than the initial read.
        return cfg["poll_interval_seconds"]


async def service_loop(be, mode, resolver):
    cache = {}
    retry_delay = 30 if mode in ("direct", "history") else FIXED_DELAYS[mode]
    while True:
        try:
            interval = await service_sync(be, mode, cache, resolver)
        except Exception:
            print(f"Slack {mode} synchronization deferred", flush=True)
            await asyncio.sleep(retry_delay)
            continue
        await asyncio.sleep(interval)


def backend_origin():
    value = os.environ["JARVIS_URL"].removesuffix("/")
    if not re.fullmatch(
            r"(?i:https?)://(?:\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::[0-9]{1,5})?", value):
        raise ValueError("Invalid backend origin")
    parsed = urlsplit(value)
    host = parsed.hostname
    if not host or parsed.port == 0:
        raise ValueError("Invalid host or port")
    if ":" in host:
        ipaddress.IPv6Address(host)
    elif re.fullmatch(r"[0-9.]+", host):
        ipaddress.IPv4Address(host)
    elif len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                               for label in host.rstrip(".").split(".")) or host.endswith(".."):
        raise ValueError("Invalid hostname")
    return parsed.scheme + "://" + parsed.netloc


def backend_client(base_url, *, config_id=None):
    headers = {}
    if config_id is not None:
        headers["X-Jarvis-Config-Id"] = config_id
    return httpx.AsyncClient(base_url=base_url, timeout=30, headers=headers,
                             follow_redirects=False, verify=tls_context(), trust_env=False)


async def run_account(base_url, config_id, pool):
    resolver = Directory()
    async with backend_client(base_url, config_id=config_id) as routing:
        async with asyncio.TaskGroup() as tasks:
            route = digest(config_id)
            queue = asyncio.Queue(maxsize=128)
            tasks.create_task(socket_account(routing, pool, route, queue))
            tasks.create_task(socket_actions(routing, resolver, route, queue))
            for mode in ("identities", "direct", "membership", "history", "outbound", "replies"):
                tasks.create_task(service_loop(routing, mode, resolver))


async def list_configs(index):
    response = await index.get("slack/configs")
    log_contract_error(response)
    response.raise_for_status()
    rows = response.json()["configs"]
    if not isinstance(rows, list):
        raise InvalidJob
    configs = {}
    for row in rows:
        if not isinstance(row, dict):
            raise InvalidJob
        key, revision = row.get("config_id"), row.get("revision")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
            print("Slack configuration rejected, missing or invalid config_id", flush=True)
            continue
        # A repeated ID cannot safely select a single account.
        if key in configs or not isinstance(revision, str) or not revision.strip():
            print("Slack configuration rejected, duplicate config_id or invalid revision", flush=True)
            configs[key] = None
        else:
            configs[key] = revision
    return {key: revision for key, revision in configs.items() if revision is not None}


async def supervise_accounts(base_url):
    running = {}
    pool = SocketPool(tls_context())
    async with backend_client(base_url) as index:
        try:
            while True:
                try:
                    desired = await list_configs(index)
                except (httpx.HTTPError, InvalidJob, ValueError, KeyError, TypeError):
                    # Existing loops reauthorize with BE on every pass.
                    print("Slack configuration refresh deferred", flush=True)
                    await asyncio.sleep(10)
                    continue
                retired = []
                for key, task in list(running.items()):
                    # Each scheduled pass reads current credentials. An edit
                    # must not restart polling or interrupt a send in progress.
                    if task.done() or key not in desired:
                        task.cancel()
                        retired.append(task)
                        del running[key]
                # Close old sessions before another worker can claim for the same ID.
                await asyncio.gather(*retired, return_exceptions=True)
                for key in desired:
                    if key not in running:
                        task = asyncio.create_task(run_account(base_url, key, pool))
                        running[key] = task
                await asyncio.sleep(10)
        finally:
            for task in running.values():
                task.cancel()
            await asyncio.gather(*running.values(), return_exceptions=True)


async def main():
    opt_in_channels()
    origin = backend_origin()
    tls_context()
    loop = asyncio.get_running_loop()
    internal = origin + "/api/v1/internal/"
    start_personal_server("slack", send_handler(loop, internal, "me"),
                          service_handler=send_handler(loop, internal, "assistant"))
    async with backend_client(origin + "/api/v1/workers/slack/") as be:
        await asyncio.gather(mining_loop(be), supervise_accounts(internal))


async def mining_loop(be):
    while True:
        try:
            job = await post(be, "claim", {})
            if job is None:
                await asyncio.sleep(5)
            else:
                await run_job(be, job)
        except LostLease:
            continue
        except Exception:
            print("Slack worker request deferred", flush=True)
            await asyncio.sleep(15)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        raise SystemExit("Slack worker startup failed") from None
