"""Streamable HTTP transport for loopback and in-process MCP targets."""
import asyncio
import json

import httpx
from fastapi import FastAPI

mounted = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
LIMIT = 1 << 20


async def rpc(client, url, payload):
    async with client.stream('POST', url, json=payload) as response:
        response.raise_for_status()
        if 'id' not in payload:
            return
        stream = response.headers.get('content-type', '').startswith('text/event-stream')
        body = bytearray()
        event = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > LIMIT:
                raise ValueError('Oversize MCP response')
            body.extend(chunk)
            if stream:
                while b'\n' in body:
                    line, _, rest = body.partition(b'\n')
                    body = bytearray(rest)
                    line = line.rstrip(b'\r')
                    if line.startswith(b'data:'):
                        event.append(line[5:].lstrip())
                    elif not line and event:
                        value = json.loads(b'\n'.join(event))
                        event.clear()
                        if value.get('id') == payload['id']:
                            return value, response.headers
        if not stream:
            value = json.loads(body)
            if value.get('id') == payload['id']:
                return value, response.headers
        raise ValueError('Missing MCP reply')


async def invoke(target, payload, port, token=None):
    local, _, path = target.partition('/')
    if local and int(local) == port:
        raise ValueError('Control port')
    transport = None if local else httpx.ASGITransport(app=mounted)
    url = f"http://127.0.0.1:{local or port}/{path}"
    headers = {'Accept': 'application/json, text/event-stream'}
    if token is not None:
        headers['Authorization'] = 'Bearer ' + token
    async with asyncio.timeout(20), httpx.AsyncClient(
            transport=transport, trust_env=False, follow_redirects=False, headers=headers, timeout=18) as client:
        init, metadata = await rpc(client, url, dict(jsonrpc='2.0', id=0, method='initialize',
            params=dict(protocolVersion='2025-06-18', capabilities={},
                        clientInfo=dict(name='Alfred', version='1'))))
        version = init['result']['protocolVersion']
        if version not in ('2025-06-18', '2025-03-26', '2025-11-25'):
            raise ValueError('Unsupported MCP version')
        client.headers['MCP-Protocol-Version'] = version
        if session := metadata.get('mcp-session-id'):
            client.headers['Mcp-Session-Id'] = session
        try:
            await rpc(client, url, dict(jsonrpc='2.0', method='notifications/initialized'))
            result, _ = await rpc(client, url, payload)
            if not isinstance(result.get('result'), dict):
                raise ValueError('Local tool unavailable')
            if token and token in json.dumps(result['result'], ensure_ascii=False):
                raise ValueError('Local tool unavailable')
            return result['result']
        finally:
            if session:
                try:
                    async with asyncio.timeout(1):
                        await client.delete(url)
                except Exception:
                    pass
