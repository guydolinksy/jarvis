"""Authorize and dispatch one local request at a time on the paired route table."""
import asyncio

from ....mcp import invoke
from ....relay import connect_device, frames, reply


async def respond(ws, frame, target, port, route_token):
    ident = frame['id']
    payload = frame['payload']
    try:
        if (not target or payload.get('id') != ident or payload.get('jsonrpc') != '2.0'
                or payload.get('method') not in ('tools/list', 'tools/call')
                or not isinstance(payload.get('params', {}), dict)):
            raise ValueError()
        request = dict(jsonrpc='2.0', id=ident, method=payload['method'], params=payload.get('params', {}))
        token = await route_token(frame['prefix'])
        result = await invoke(target, request, port, token)
    except Exception:
        result = None
    await reply(ws, ident, result)


async def serve(origin, token, routes, port, ready, route_token):
    async with connect_device(origin, token) as ws, asyncio.TaskGroup() as tasks:
        registered = False
        pending = None
        async for frame in frames(ws, routes.keys()):
            match frame['type']:
                case 'ready':
                    registered = True
                    ready()
                case 'call':
                    if not registered or (pending and not pending.done()):
                        raise ValueError()
                    pending = tasks.create_task(respond(ws, frame, routes.get(frame['prefix']), port, route_token))
                case _:
                    raise ValueError()
