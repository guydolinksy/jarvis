"""Maintain Slack app connections and acknowledge and demultiplex envelopes."""
import asyncio
import json
import re
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import connect

from .blocks import ACTION
from .web import InvalidJob, digest


class SocketPool:
    """Slack balances all installations of an app across its open sockets."""

    def __init__(self, tls):
        self.tls = tls
        self.routes = {}
        self.sessions = {}
        self.apps = {}

    def register(self, route, token, queue):
        if token not in self.sessions:
            self.sessions[token] = asyncio.create_task(self.listen(token))
        self.routes[route] = token, queue

    async def remove(self, route):
        token, _ = self.routes.pop(route)
        if not any(key == token for key, _ in self.routes.values()):
            task = self.sessions.pop(token)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def listen(self, token):
        while True:
            try:
                async with httpx.AsyncClient(verify=self.tls, trust_env=False) as client:
                    response = await client.post("https://slack.com/api/apps.connections.open",
                                                 headers={"Authorization": "Bearer " + token})
                    data = response.raise_for_status().json()
                url = data["url"]
                parsed = urlsplit(url)
                if (data.get("ok") is not True or parsed.scheme != "wss" or parsed.username
                        or parsed.port not in (None, 443) or not parsed.hostname.endswith(".slack.com")):
                    raise InvalidJob
                async with connect(url, ssl=self.tls, proxy=None, max_size=2**22) as socket:
                    hello = json.loads(await asyncio.wait_for(socket.recv(), 15))
                    app = hello["connection_info"]["app_id"]
                    if hello["type"] != "hello" or not re.fullmatch(r"A[A-Z0-9]+", app):
                        raise InvalidJob
                    self.apps[token] = app
                    async for raw in socket:
                        envelope = json.loads(raw)
                        if envelope["type"] == "disconnect":
                            break
                        if "envelope_id" not in envelope:
                            continue
                        await socket.send(json.dumps({"envelope_id": envelope["envelope_id"]}))
                        if envelope["type"] == "interactive":
                            self.dispatch(app, envelope.get("payload"))
            except Exception:
                print("Slack Socket Mode unavailable", flush=True)
                await asyncio.sleep(5)
            finally:
                self.apps.pop(token, None)

    def dispatch(self, app, payload):
        try:
            action, = payload["actions"]
            route, _ = action["action_id"].removeprefix(ACTION).split(".")
            # The action ID selects a candidate only. BE checks the bound post and owner.
            if not action["action_id"].startswith(ACTION) or payload["api_app_id"] != app:
                return
            token, queue = self.routes[route]
            if self.apps.get(token) == app:
                queue.put_nowait((app, digest(token), payload))
        except (KeyError, TypeError, ValueError, AttributeError):
            return
        except asyncio.QueueFull:
            print("Slack action queue full", flush=True)
