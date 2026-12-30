"""Trusted configuration and session checks shared by Telegram workflows."""
import ipaddress
import json
import os
import re
import ssl

import httpx

from bot import USER

ROOT = "/api/v1/internal/telegram"
INSTANCE = "api.telegram.org"
CONFIG_HEADER = "X-Jarvis-Config-Id"
workers = {}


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


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{32}", value))


def backend(config_id=None):
    headers = {CONFIG_HEADER: config_id} if config_id is not None else {}
    return httpx.AsyncClient(base_url=origin, verify=api_tls, trust_env=False, timeout=10,
                             headers=headers)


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


def read_opt_in():
    try:
        values = json.loads(os.environ.get("REQUIRE_OPT_IN_CHANNELS", "[]"))
        if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
            raise ValueError
        return frozenset(values)
    except ValueError:
        raise SystemExit("REQUIRE_OPT_IN_CHANNELS requires a JSON array of channel IDs") from None


# Group discovery is disabled. This deployment setting never filters private DMs.
OPT_IN_CHANNELS = read_opt_in()


async def settings(api):
    response = await api.get(ROOT)
    config = response.raise_for_status().json()
    if (config["instance"] != INSTANCE or not USER.fullmatch(config["bot_id"])
            or not config["revision"] or not config["credential_id"] or "bot_token" in config
            or config.get("config_id", api.headers[CONFIG_HEADER]) != api.headers[CONFIG_HEADER]):
        raise ValueError
    return config


def identity(config):
    return config["bot_id"], config["credential_id"]


def poll_timeout(config):
    if "poll_interval_seconds" not in config:
        raise ValueError("Missing required poll_interval_seconds")
    seconds = config["poll_interval_seconds"]
    if type(seconds) is not int or not 1 <= seconds <= 20:
        raise ValueError("Invalid poll_interval_seconds, expected an integer from 1 to 20")
    return seconds


async def check(worker, api, bot, config):
    current = await settings(api)
    if (workers.get(worker.config_id) is not worker or worker.bot is not bot
            or identity(current) != identity(config) or current["revision"] != config["revision"]):
        raise ValueError
