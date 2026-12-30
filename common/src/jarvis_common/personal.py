"""Private connector listener for personal and service-account sends."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from .sessions import personal_resolver, strict_json

Handler = Callable[[dict], tuple[int, dict]]
_ERRORS = {403: "forbidden", 409: "stale", 422: "invalid",
           424: "freshness_unavailable", 501: "unsupported",
           503: "unavailable", 502: "uncertain"}
_STRINGS = {"user_id", "config_id", "channel", "text", "at", "as"}
_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)
_MAX_BODY = 256 * 1024


def _payload(raw: bytes) -> dict:
    data = strict_json(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.keys() != _STRINGS:
        raise ValueError
    if any(not isinstance(data[k], str) or not data[k].strip() for k in _STRINGS):
        raise ValueError
    if len(data["text"]) > 4000 or data["as"] not in ("me", "assistant"):
        raise ValueError
    at = data["at"]
    if not _TIMESTAMP.fullmatch(at) or datetime.fromisoformat(at) > datetime.now(UTC):
        raise ValueError
    # Reject escaped lone surrogates before passing text downstream.
    json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return data


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Never emit a traceback containing request data or connector exceptions.
        pass


def start_personal_server(platform: str, handler: Handler | None = None, *,
                          service_handler: Handler | None = None) -> ThreadingHTTPServer:
    """Route private sends only to the handler for the requested identity."""
    if platform not in ("slack", "mattermost", "email", "jabber", "teams", "telegram"):
        raise ValueError("Unknown connector platform")
    needs_grant = handler is not None or (platform == "email" and service_handler is not None)
    resolve = personal_resolver(platform) if needs_grant else None

    class Request(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(10)
            super().setup()

        def log_message(self, *args):
            pass

        def send_error(self, code, message=None, explain=None):
            # The HTTP parser's default error pages can reflect request details.
            self._reply(422)

        def _reply(self, status, message_id=None):
            self.close_connection = True
            body = {"message_id": message_id} if status == 200 else {"error": _ERRORS[status]}
            raw = json.dumps(body).encode("ascii")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            if self.path != "/send":
                return self._reply(422)
            lengths = self.headers.get_all("Content-Length", [])
            if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                    or not lengths[0].isascii() or not lengths[0].isdigit()
                    or len(lengths[0]) > 6 or not 0 < int(lengths[0]) <= _MAX_BODY):
                return self._reply(422)
            size = int(lengths[0])
            try:
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError
                payload = _payload(raw)
            except (ValueError, RecursionError, OSError):
                return self._reply(422)

            personal = payload["as"] == "me"
            send = handler if personal else service_handler
            if send is None:
                return self._reply(501)
            if personal or platform == "email":
                if resolve is None:
                    return self._reply(503)
                try:
                    resolve(payload)
                except (PermissionError, ValueError):
                    return self._reply(403)
                except Exception:
                    return self._reply(503)

            # Once dispatched, even a malformed result can represent a completed send.
            try:
                status, body = send(payload)
                if not isinstance(status, int) or not isinstance(body, dict):
                    raise ValueError
                if status == 200:
                    message_id = body["message_id"]
                    if not isinstance(message_id, str) or not message_id.strip():
                        raise ValueError
                elif status not in _ERRORS or body.get("error") != _ERRORS[status]:
                    raise ValueError
            except Exception:
                return self._reply(502)
            self._reply(status, message_id if status == 200 else None)

    server = _Server(("0.0.0.0", 8091), Request)
    Thread(target=server.serve_forever, name="personal-send", daemon=True).start()
    return server
