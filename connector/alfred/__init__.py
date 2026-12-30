"""Trusted BE host for the paired Alfred workflows."""
import asyncio
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response, WebSocket
from starlette.requests import HTTPConnection

from jarvis.auth import current
from jarvis.core import cfg, digest

from .protocol.http import Artifact, Confirmation, IssueCode, Pair, Redemption, Renewal, bearer
from .protocol.socket import DesktopSocket
from .skills.artifacts.scripts.workflow import artifact_get, upload
from .skills.pairing.scripts import workflow as pairing
from .skills.reverse_mcp.scripts.workflow import relay_call, relay_routes, serve
from .skills.transcript.scripts.workflow import submit

__all__ = ['router', 'require_device', 'send_as_user', 'artifact_get', 'relay_routes', 'relay_call']

router = APIRouter(prefix='/api/alfred')


def send_as_user(user_id, config_id, channel, text):
    """Alfred device pairing grants no personal sending authority."""
    return 501, {'error': 'unsupported'}


def _owner(request: Request, user=Depends(current)):
    public = urlsplit(cfg.public_url)
    origins = request.headers.getlist('origin')
    if (request.headers.get('sec-fetch-site', 'same-origin') != 'same-origin'
            or ((origins or request.method != 'GET')
                and origins != [f'{public.scheme}://{public.netloc}'])):
        raise HTTPException(403, 'Same-origin request required')
    return user['id']


def _native(request: Request):
    if ('origin' in request.headers or request.scope.get('query_string')
            or any(key.startswith('sec-fetch-') for key in request.headers)):
        raise HTTPException(403, 'Desktop request required')


@router.post('/pair', dependencies=[Depends(_native)])
def pair(data: Pair):
    return pairing.pair(data.name)


@router.post('/codes')
def issue_code(data: IssueCode, request: Request, uid=Depends(_owner)):
    return pairing.issue_code(uid, digest(request.cookies.get('jarvis', '')))


@router.delete('/codes', status_code=204)
def cancel_code(uid=Depends(_owner)):
    pairing.cancel_code(uid)


@router.post('/redeem', dependencies=[Depends(_native)])
def redeem(data: Redemption):
    if data.credential in data.name:
        raise HTTPException(422, 'Invalid device name')
    return pairing.redeem(data.code, data.name, digest(data.credential))


@router.post('/renew', dependencies=[Depends(_native)])
def renew(data: Renewal, request: Request):
    return pairing.renew(digest(bearer(request)), digest(data.credential))


@router.post('/preview')
def preview(data: Confirmation, uid=Depends(_owner)):
    return pairing.preview(data.state)


@router.post('/register')
def register(data: Confirmation, request: Request, uid=Depends(_owner)):
    return pairing.register(data.state, uid, digest(request.cookies.get('jarvis', '')))


@router.get('/devices')
def devices(uid=Depends(_owner)):
    return pairing.devices(uid)


@router.delete('/devices/{id}', status_code=204)
def revoke(id: str, uid=Depends(_owner)):
    pairing.revoke(id, uid)


def _lookup(request: HTTPConnection):
    return pairing.lookup(digest(bearer(request)))


def require_device(row=Depends(_lookup)):
    return pairing.require_active(row)


@router.get('/status', responses={202: {'description': 'Awaiting confirmation'}})
def status(row=Depends(_lookup)):
    device = pairing.status(row)
    return Response(status_code=202) if device is None else device


@router.websocket('/ws')
async def reverse_mcp(ws: WebSocket):
    desktop = DesktopSocket(ws)
    if 'origin' in ws.headers or ws.scope.get('query_string'):
        await desktop.close(1008)
        return
    try:
        token_hash = digest(bearer(ws))
        device = await asyncio.to_thread(lambda: require_device(pairing.lookup(token_hash)))
    except HTTPException:
        await desktop.close(1008)
        return
    await serve(desktop, device, token_hash)


@router.post('/ingest')
def ingest(items: list[Artifact] = Body(min_length=1), device=Depends(require_device)):
    return upload(device, items)


@router.post('/transcript')
def transcript(items: list[Artifact] = Body(min_length=1, max_length=1), device=Depends(require_device)):
    return submit(device, items)
