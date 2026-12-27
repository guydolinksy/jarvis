"""Alfred WebSocket frames, JSON-RPC correlation and keepalive."""
import asyncio
import json
import re
from time import monotonic

from fastapi import WebSocket, WebSocketDisconnect

PREFIX = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}')
MAX_BYTES = 1024 * 1024


def valid_payload(payload):
    if not isinstance(payload, dict) or set(payload) - {'method', 'params'}:
        return False
    params = payload.get('params', {})
    if not isinstance(params, dict):
        return False
    if payload.get('method') == 'tools/list':
        return not set(params) - {'cursor'} and isinstance(params.get('cursor', ''), str)
    return (payload.get('method') == 'tools/call' and not set(params) - {'name', 'arguments'}
            and isinstance(params.get('name'), str) and bool(params['name'].strip())
            and isinstance(params.get('arguments', {}), dict))


def _encode(frame):
    raw = json.dumps(frame, allow_nan=False, ensure_ascii=False, separators=(',', ':'))
    if len(raw.encode()) > MAX_BYTES:
        raise ValueError('Frame too large')
    return raw


def call_frame(key, prefix, payload):
    rpc = {'jsonrpc': '2.0', 'id': key, 'method': payload['method'], 'params': payload.get('params', {})}
    return _encode({'type': 'call', 'id': key, 'prefix': prefix, 'payload': rpc})


def registration(frame):
    prefixes = frame.get('prefixes')
    if (set(frame) != {'type', 'prefixes'} or frame['type'] != 'register'
            or not isinstance(prefixes, list) or len(prefixes) > 128
            or not all(isinstance(p, str) and PREFIX.fullmatch(p) for p in prefixes)
            or len(set(prefixes)) != len(prefixes)):
        raise ValueError('Invalid routes')
    return prefixes


def response(frame):
    key, rpc = frame.get('id'), frame.get('payload')
    if (set(frame) != {'type', 'id', 'payload'} or not isinstance(key, str)
            or not isinstance(rpc, dict) or rpc.get('jsonrpc') != '2.0' or rpc.get('id') != key
            or set(rpc) not in ({'jsonrpc', 'id', 'result'}, {'jsonrpc', 'id', 'error'})
            or not isinstance(rpc.get('result', rpc.get('error')), dict)):
        raise ValueError('Invalid reply')
    _encode(rpc)
    return key, rpc


async def _receive(ws):
    message = await ws.receive()
    if message['type'] == 'websocket.disconnect':
        raise WebSocketDisconnect(message['code'])
    text = message.get('text')
    if not text or len(text.encode()) > MAX_BYTES:
        raise ValueError('Expected text frame')
    frame = json.loads(text)
    if not isinstance(frame, dict):
        raise ValueError('Expected object')
    return frame


class DesktopSocket:
    def __init__(self, ws: WebSocket):
        self.ws = ws

    async def close(self, code):
        await self.ws.close(code=code)

    async def open(self):
        await self.ws.accept()
        return registration(await asyncio.wait_for(_receive(self.ws), 10))

    async def ready(self, *, initial=False):
        await asyncio.wait_for(self.ws.send_json({'type': 'ready'}), 5)
        if initial:
            self.ping = monotonic() + 10
            self.last_pong = monotonic()

    async def keepalive(self):
        if monotonic() - self.last_pong >= 25:
            raise TimeoutError
        if monotonic() >= self.ping:
            await asyncio.wait_for(self.ws.send_json({'type': 'ping'}), 5)
            self.ping = monotonic() + 10

    def acknowledge_pong(self):
        self.last_pong = monotonic()

    async def send(self, frame):
        await asyncio.wait_for(self.ws.send_text(frame), 5)

    async def receive(self, timeout):
        frame = await asyncio.wait_for(_receive(self.ws), timeout)
        if frame == {'type': 'pong'}:
            return 'pong', None
        if frame.get('type') == 'register':
            return 'register', registration(frame)
        if frame.get('type') == 'response':
            return 'response', response(frame)
        raise ValueError('Unexpected frame')
