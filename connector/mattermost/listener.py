"""Serve the Mattermost callback on the existing private worker."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from threading import Thread

from skills.callbacks.scripts.callbacks import Actions, PATH


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != PATH:
            self.send_error(404)
            return
        try:
            self.connection.settimeout(10)
            length = int(self.headers.get("Content-Length", "0"))
            if (not 0 < length <= 65536 or self.headers.get("Transfer-Encoding")
                    or self.headers.get_content_type() != "application/json"):
                raise ValueError("Expected JSON")
            data = json.loads(self.rfile.read(length))
            self.server.actions.click(data, self.server.services)
        except (ValueError, TypeError, KeyError, RecursionError):
            self.send_error(400, "Invalid action")
            return
        except Exception as error:
            print("Action failed", type(error).__name__)
            self.send_error(503, "Action unavailable")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


def listen(services):
    actions = Actions()
    server = ThreadingHTTPServer(("0.0.0.0", int(os.getenv("MATTERMOST_ACTION_PORT", "8080"))), Callback)
    server.actions = actions
    server.services = services
    Thread(target=server.serve_forever, daemon=True).start()
    return actions
