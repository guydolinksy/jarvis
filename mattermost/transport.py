"""HTTP and verified HTTPS transport for Jarvis and Mattermost."""
from concurrent.futures import CancelledError
from contextvars import ContextVar
from http.client import HTTPConnection
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
import socket
import json
import os
import re
import ssl
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def build_context():
    context = ssl.create_default_context()
    if "JARVIS_CA_FILE" in os.environ:
        context.load_verify_locations(cafile=os.environ["JARVIS_CA_FILE"])
    return context


tls = build_context()
http = build_opener(NoRedirect, HTTPSHandler(context=tls))
# Stop long scans between requests when the service configuration is retired.
worker_stop = ContextVar("worker_stop", default=None)


def origin(value):
    parsed = urlsplit(value)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
            or parsed.port == 0 or parsed.netloc.endswith(":")
            or re.search(r"[\x00-\x20\x7f?#\\]", value) or "*" in parsed.netloc):
        raise ValueError("Expected an HTTP or HTTPS site URL")
    host = parsed.hostname
    if ":" in host:
        IPv6Address(host)
    elif re.fullmatch(r"[0-9.]+", host):
        IPv4Address(host)
    elif len(host) > 253 or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")):
        raise ValueError("Invalid hostname")
    return value.rstrip("/")


def request(url, token, body=None, *, expected_status=None, config_id=None):
    stop = worker_stop.get()
    if stop is not None and stop.is_set():
        raise CancelledError
    if not isinstance(token, str) or not token.strip() or "\n" in token or "\r" in token:
        raise ValueError("Missing or malformed token")
    req = Request(url, data=None if body is None else json.dumps(body).encode(),
                  headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    if config_id is not None:
        req.add_header("X-Jarvis-Config-Id", config_id)
    with http.open(req, timeout=20) as response:
        if expected_status is not None and response.status != expected_status:
            raise ValueError("Unexpected HTTP status")
        data = response.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("Response too large")
        return json.loads(data) if data else None


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch("[a-z0-9]{26}", value):
        raise ValueError("Invalid Mattermost ID")
    return value


def posts(base, token, channel, before=None):
    params = {"per_page": 50}
    if before:
        params["before"] = identifier(before)
    page = request(f"{base}/api/v4/channels/{identifier(channel)}/posts?{urlencode(params)}", token)
    for post_id in page["order"]:
        post = page["posts"][identifier(post_id)]
        if post["channel_id"] != channel or post["id"] != post_id:
            raise ValueError("Unexpected post scope")
        yield post


LOCAL_SITES = {"http://localhost:8080/local/mattermost", "http://localhost:8080/mock/mattermost"}
PRIVATE = tuple(map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))


def allowed_destination(address):
    ip = ip_address(address)
    if isinstance(ip, IPv6Address) and (ip.ipv4_mapped or ip.sixtofour or ip.teredo
            or ip.is_site_local or ip.scope_id or ip in ip_network("64:ff9b::/96")):
        return False
    if (ip.is_multicast or ip.is_reserved or ip.is_link_local or ip.is_loopback or ip.is_unspecified
            or str(ip) in ("168.63.129.16", "fd00:ec2::254")):
        return False
    return ip.is_global or any(ip in network for network in PRIVATE)


def pending_account(base, token):
    """Pin the normal account read to an approved address before trusting an edited site."""
    parts = urlsplit(origin(base))
    host = parts.hostname
    port = parts.port or 443
    if not re.fullmatch(r"[!-~]+", token):
        raise ValueError("Invalid service token")
    if base in LOCAL_SITES:
        targets = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))]
    else:
        if (parts.scheme != "https" or not base.isascii() or "%" in base
                or host in ("localhost", "metadata", "metadata.google.internal")
                or host.endswith((".localhost", ".localdomain"))
                or not re.fullmatch(r"(?:/[a-zA-Z0-9_~-][a-zA-Z0-9._~-]*)*", parts.path)):
            raise ValueError("Invalid Mattermost destination")
        targets = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not targets or not all(allowed_destination(item[4][0]) for item in targets):
            raise ValueError("Unsupported Mattermost destination")
    family, kind, proto, _, address = targets[0]
    stop = worker_stop.get()
    if stop is not None and stop.is_set():
        raise CancelledError
    with socket.socket(family, kind, proto) as sock:
        sock.settimeout(20)
        sock.connect(address)
        connection = HTTPConnection(host, port, timeout=20)
        connection.auto_open = False
        try:
            connection.sock = sock if base in LOCAL_SITES else tls.wrap_socket(sock, server_hostname=host)
            connection.request("GET", parts.path + "/api/v4/users/me",
                               headers={"Host": parts.netloc, "Authorization": "Bearer " + token,
                                        "Connection": "close"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ValueError("Mattermost account unavailable")
                data = response.read(1024 * 1024 + 1)
                if len(data) > 1024 * 1024:
                    raise ValueError("Oversized account response")
                return json.loads(data)
        finally:
            connection.close()
