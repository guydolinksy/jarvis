"""WebSocket transport, heartbeat and response framing for a single connection."""
import asyncio
import json

from websockets.asyncio.client import connect

from .mcp import LIMIT


class Direct(connect):
    def process_redirect(self, exc):
        # Never forward a device credential to a redirected host.
        return exc


def connect_device(origin, token):
    return Direct('ws' + origin[4:] + '/api/alfred/ws',
                  additional_headers={'Authorization': 'Bearer ' + token},
                  proxy=None, open_timeout=10, close_timeout=2,
                  max_size=LIMIT, ping_interval=None)


async def frames(ws, prefixes):
    await ws.send(json.dumps(dict(type='register', prefixes=list(prefixes))))
    while True:
        raw = await asyncio.wait_for(ws.recv(), 25)
        if not isinstance(raw, str):
            raise ValueError()
        frame = json.loads(raw)
        if frame['type'] == 'ping':
            await ws.send('{"type":"pong"}')
        else:
            yield frame


async def reply(ws, ident, result):
    envelope = dict(jsonrpc='2.0', id=ident)
    response = dict(type='response', id=ident, payload=envelope)
    try:
        if result is None:
            raise ValueError()
        envelope['result'] = result
        encoded = json.dumps(response, allow_nan=False)
        if len(encoded) > LIMIT:
            raise ValueError()
    except (ValueError, TypeError, RecursionError):
        envelope.pop('result', None)
        envelope['error'] = dict(code=-32603, message='Local tool unavailable')
        encoded = json.dumps(response)
    await ws.send(encoded)
