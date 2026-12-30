"""Private Jarvis HTTP transport for the trusted host and workflows."""
import ipaddress
import os
import re
import ssl

import httpx

ROOT = "/api/v1/internal/teams"
CONFIG_HEADER = "X-Jarvis-Config-Id"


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


def scoped(api, config):
    if config.get("config_id", api.headers[CONFIG_HEADER]) != api.headers[CONFIG_HEADER]:
        raise ValueError
    if "poll_interval_seconds" not in config:
        error = "Teams configuration rejected: missing poll_interval_seconds."
    elif (type(config["poll_interval_seconds"]) is not int
          or not 1 <= config["poll_interval_seconds"] <= 120):
        error = "Teams configuration rejected: poll_interval_seconds must be an integer from 1 to 120."
    else:
        return config
    # Callers suppress provider exceptions, so report only this safe contract error here.
    print(error, flush=True)
    raise ValueError(error)


async def settings(api):
    response = await api.get(ROOT)
    if response.status_code in (403, 404):
        return None
    return scoped(api, response.raise_for_status().json())


async def post(api, route, data):
    response = await api.post(ROOT + "/" + route, json=data)
    response.raise_for_status()
    if response.status_code != 204:
        return response.json()
