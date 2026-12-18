"""HTTP and verified HTTPS transport for Jarvis and Mattermost."""
from ipaddress import IPv4Address, IPv6Address
import json
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http = build_opener(NoRedirect)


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


def request(url, token, body=None, *, expected_status=None):
    if not isinstance(token, str) or not token.strip() or "\n" in token or "\r" in token:
        raise ValueError("Missing or malformed token")
    req = Request(url, data=None if body is None else json.dumps(body).encode(),
                  headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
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
