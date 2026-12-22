"""Stateless MCP Streamable HTTP. Credentials are submitted only to the browser API."""
import hmac
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import sender
from .core import cfg, db, now
from .enrollment import active
from .mining import authorize, enqueue, platforms

router = APIRouter()
VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26')
NAMES = ['slack', 'jabber', 'mattermost']
SENDERS = {'send_jabber_message': 'jabber', 'send_teams_message': 'teams'}
TOOLS = {
    'send_teams_message': 'Send one explicitly requested Teams DM to a work email. Never retry.',
    'connect_platform': 'Return a secure setup link. Never ask for credentials in chat.',
    'mining_status': 'List permitted platforms, connection state and mining status.',
    'enqueue_mining': 'Start Slack or Mattermost mining for this user.',
    'send_jabber_message': 'Send one explicitly requested message from the dedicated service account. Never retry.',
}


def principal(request: Request, auth: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
    secret = cfg.jarvis_mcp_token
    owner = request.headers.get('x-jarvis-user')
    if (len(request.headers.getlist('authorization')) != 1 or not owner or not re.fullmatch(r'[0-9a-f]{24}', owner)
            or len(request.headers.getlist('x-jarvis-user')) != 1 or not secret or len(secret.get_secret_value()) < 32
            or not hmac.compare_digest(secret.get_secret_value().encode(), auth.credentials.encode())
            or request.headers.get('origin') not in (None, cfg.librechat_url)):
        raise HTTPException(403, 'Untrusted chat caller')
    matches = {r['uid'] for r in db.onboarding.find({
        'org': cfg.org_id, 'owner': owner,
        'verified_until': {'$gt': now()}}, {'uid': 1}) if r['_id'] == r['uid']}
    if len(matches) != 1 or not active(next(iter(matches))):
        raise HTTPException(403, 'No unique active user')
    return matches.pop()


def schema(name):
    fields = {} if name == 'mining_status' else {'platform': {'type': 'string', 'enum': NAMES}}
    if name == 'send_teams_message':
        fields = {'recipient': {'type': 'string', 'format': 'email'},
                  'text': {'type': 'string', 'maxLength': 4000}}
    elif name == 'send_jabber_message':
        fields = {'recipient': {'type': 'string', 'maxLength': 512, 'description': 'Bare Jabber JID'},
                  'text': {'type': 'string', 'maxLength': 4000},
                  'thread': {'type': 'string', 'maxLength': 1024,
                             'description': 'Explicit onboarding selects the verified onboarding chat before sending.'}}
    elif name == 'enqueue_mining':
        fields['platform']['enum'] = ['slack', 'mattermost']
    if name in SENDERS:
        fields['config_id'] = {'type': 'string', 'pattern': '^[0-9a-f]{32}$',
                               'description': 'Account ID from connector settings. Required when multiple accounts are available.'}
    return dict(name=name, description=TOOLS[name],
                inputSchema={'type': 'object', 'properties': fields,
                             'required': [k for k in fields if k not in ('thread', 'config_id')], 'additionalProperties': False})


def call(uid, name, args):
    if name in SENDERS:
        return sender.send(uid, SENDERS[name], args)
    if name == 'mining_status' and args == {}:
        return [{k: p[k] for k in ('platform', 'configured', 'status')} for p in platforms(uid)]
    if not isinstance(args, dict) or set(args) != {'platform'} or args['platform'] not in NAMES:
        raise HTTPException(422, 'Expected platform only')
    platform = args['platform']
    authorize(uid, platform)
    if name == 'connect_platform':
        if platform == 'jabber':
            return {'url': cfg.public_url + '/?platform=jabber',
                    'instruction': 'Generate an upload token for Alfred locally. Never paste it into chat.'}
        return {'url': cfg.public_url + '/?platform=' + platform,
                'instruction': 'Sign in and save credentials in the secure form. Never paste them here.'}
    if name == 'enqueue_mining':
        return enqueue(uid, platform)
    raise HTTPException(422, 'Unknown tool')


@router.post('/api/mcp')
def rpc(message: dict, uid=Depends(principal)):
    return handle(message, uid, tuple(TOOLS), 'workspace')


@router.post('/api/mcp/inbound')
def inbound_rpc(message: dict, uid=Depends(principal)):
    # Untrusted channel text must never initiate a send or a personal import.
    return handle(message, uid, ('connect_platform', 'mining_status'), 'workspace-inbound')


def handle(message, uid, allowed, server):
    envelope = {'jsonrpc': '2.0', 'id': message.get('id')}

    def error(code, reason):
        return {**envelope, 'error': {'code': code, 'message': reason}}

    method = message.get('method')
    params = message.get('params', {})
    if message.get('jsonrpc') != '2.0' or not isinstance(method, str) or not isinstance(params, dict):
        return error(-32600, 'Invalid request')
    if 'id' not in message:
        return Response(status_code=202)
    if method == 'initialize':
        version = params.get('protocolVersion')
        result = dict(protocolVersion=version if version in VERSIONS else VERSIONS[0],
                      capabilities={'tools': {'listChanged': False}},
                      serverInfo={'name': server, 'version': '1.0.0',
                                  'title': 'Messaging tools' if server == 'workspace' else 'Inbound messaging tools'})
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': [schema(name) for name in allowed
                            if name not in SENDERS or sender.can_send(uid, SENDERS[name])]}
    elif method == 'tools/call':
        if params.get('name') not in allowed:
            return error(-32602, 'Unknown tool')
        try:
            output = call(uid, params['name'], params.get('arguments', {}))
            result = {'content': [{'type': 'text', 'text': json.dumps(output)}]}
        except HTTPException as exc:
            result = {'isError': True, 'content': [{'type': 'text', 'text': exc.detail}]}
    else:
        return error(-32601, 'Method not found')
    return {**envelope, 'result': result}
