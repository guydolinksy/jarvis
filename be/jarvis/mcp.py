"""Private owner-verified tool execution for the Jarvis MCP gateway."""
from hashlib import sha256
import re

from fastapi import APIRouter, HTTPException, Request

from . import alfred, calendar, contact, feed, schedules, sender, storage
from .core import cfg, db, now
from .enrollment import active
from .mining import authorize, enqueue, platforms

router = APIRouter()
NAMES = ['slack', 'jabber', 'mattermost', 'email', 'outlook']
SENDERS = {'send_email_message': 'email', 'send_jabber_message': 'jabber', 'send_teams_message': 'teams', 'send_telegram_message': 'telegram'}
TOOLS = {
    'contact_user': 'Queue a private message from Jarvis to the authenticated owner. A queued message is unconfirmed. Do not retry.',
    'alfred_routes': 'List the owner’s connected Alfred devices and advertised tool prefixes.',
    'alfred_call': 'List or invoke tools on one connected Alfred device and prefix.',
    'artifact_get': 'Read one Alfred artifact owned by the signed-in user from a currently paired device.',
    'search_conversations': 'Search the signed-in owner’s imported chat history.',
    'send_email_message': 'Queue one explicitly requested email to a verified Jarvis user. Never retry.',
    'send_telegram_message': 'Send one explicitly requested private DM to a linked Telegram user ID. Never retry.',
    'send_teams_message': 'Send one explicitly requested Teams DM to a work email. Never retry.',
    'connect_platform': 'Return a secure setup link. Never ask for credentials in chat.',
    'mining_status': 'List permitted platforms, connection state and mining status.',
    'enqueue_mining': 'Start Slack or Mattermost mining for this user.',
    'send_jabber_message': 'Send one explicitly requested message from the dedicated service account. Never retry.',
}


def principal(request, body):
    headers = request.headers.getlist('authorization')
    proof = re.fullmatch(r'Bearer ([A-Za-z0-9_-]{43})', headers[0]) if len(headers) == 1 else None
    uid, owner = body.get('uid'), body.get('owner')
    if (not proof or not isinstance(uid, str) or not uid or body.get('org') != cfg.org_id
            or not isinstance(owner, str) or not re.fullmatch(r'[0-9a-f]{24}', owner)):
        raise HTTPException(403, 'Invalid tool authorization')
    digest = sha256(proof[1].encode('ascii')).hexdigest()
    if not db.mcp_credentials.find_one({'_id': uid, 'org': cfg.org_id, 'owner': owner,
                                        'digest': digest, 'active': True}, {'_id': 1}):
        raise HTTPException(403, 'Invalid tool authorization')
    matches = {r['uid'] for r in db.onboarding.find({
        'org': cfg.org_id, 'owner': owner,
        'verified_until': {'$gt': now()}}, {'uid': 1}) if r['_id'] == r['uid']}
    account = active(uid) if matches == {uid} else None
    if (not account or account['owner'] != owner
            or not db.enrollments.find_one({'_id': uid, 'org': cfg.org_id}, {'_id': 1})):
        raise HTTPException(403, 'No unique active owner')
    return uid, owner, digest


def schema(name):
    if name == 'search_conversations':
        return feed.schema()
    if name in storage.TOOLS:
        return storage.schema(name)
    if name == 'contact_user':
        return dict(name=name, description=TOOLS[name], inputSchema=contact.Contact.model_json_schema(),
                    annotations={'readOnlyHint': False, 'idempotentHint': False})
    if name in schedules.TOOLS:
        return schedules.schema(name)
    if name in ('alfred_routes', 'alfred_call'):
        fields = {} if name == 'alfred_routes' else {
            'device_id': {'type': 'string', 'minLength': 1},
            'prefix': {'type': 'string', 'minLength': 1},
            'payload': {'type': 'object', 'additionalProperties': False, 'required': ['method', 'params'],
                        'properties': {'method': {'enum': ['tools/list', 'tools/call'], 'type': 'string'},
                                       'params': {'type': 'object', 'description': 'Empty for listing, name and arguments for calls.'}}}}
        return dict(name=name, description=TOOLS[name], annotations={'readOnlyHint': not fields},
                    inputSchema={'type': 'object', 'additionalProperties': False,
                                 'properties': fields, 'required': list(fields)})
    if name == 'artifact_get':
        return dict(name=name, description=TOOLS[name], annotations={'readOnlyHint': True},
                    inputSchema={'type': 'object', 'additionalProperties': False, 'required': ['id'],
                                 'properties': {'id': {'type': 'string', 'pattern': '^alfred-[0-9a-f]{32}$'}}})
    if name in calendar.TOOLS:
        return calendar.schema(name)
    fields = {} if name == 'mining_status' else {'platform': {'type': 'string', 'enum': NAMES}}
    if name == 'send_telegram_message':
        fields = {'recipient': {'type': 'string', 'pattern': '^[1-9][0-9]{0,15}$'},
                  'text': {'type': 'string', 'maxLength': 4000}}
    elif name in ('send_teams_message', 'send_email_message'):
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
    if name == 'search_conversations':
        return feed.call(uid, args)
    if name in storage.TOOLS:
        return storage.call(uid, name, args)
    if name in schedules.TOOLS:
        return schedules.call(uid, name, args)
    if name == 'artifact_get':
        return alfred.artifact_get(uid, args)
    if name in ('alfred_routes', 'alfred_call'):
        from alfred_connector import relay_routes, relay_call
        if name == 'alfred_routes' and not args:
            return relay_routes(uid)
        if (name == 'alfred_call' and set(args) == {'device_id', 'prefix', 'payload'}
                and isinstance(args['payload'], dict) and set(args['payload']) == {'method', 'params'}):
            return relay_call(uid, args['device_id'], args['prefix'], args['payload'])
        raise HTTPException(422, 'Invalid Alfred request')
    if name in calendar.TOOLS:
        return calendar.call(uid, name, args)
    if name in SENDERS:
        return sender.send(uid, SENDERS[name], args)
    if name == 'mining_status' and args == {}:
        return [{k: p[k] for k in ('platform', 'configured', 'status')} for p in platforms(uid)]
    if not isinstance(args, dict) or set(args) != {'platform'} or args['platform'] not in NAMES:
        raise HTTPException(422, 'Expected platform only')
    platform = args['platform']
    authorize(uid, platform)
    if name == 'connect_platform':
        if platform in ('jabber', 'outlook'):
            return {'url': cfg.public_url + '/?platform=' + platform,
                    'instruction': 'Generate an upload token for Alfred locally. Never paste it into chat.'}
        return {'url': cfg.public_url + '/?platform=' + platform,
                'instruction': 'Sign in and save credentials in the secure form. Never paste them here.'}
    if name == 'enqueue_mining':
        return enqueue(uid, platform)
    raise HTTPException(422, 'Unknown tool')


@router.post('/internal/tools')
def execute(request: Request, body: dict):
    uid, owner, proof = principal(request, body)
    allowed = (*TOOLS, *calendar.TOOLS, *schedules.TOOLS, *storage.TOOLS)
    fields = {'uid', 'org', 'owner', 'operation'}
    if body.get('operation') == 'list' and set(body) == fields:
        return {'tools': [schema(name) for name in allowed
                          if name not in SENDERS or sender.can_send(uid, SENDERS[name])]}
    if (body.get('operation') != 'call' or set(body) != fields | {'name', 'arguments'}
            or not isinstance(body['arguments'], dict) or body['name'] not in allowed):
        raise HTTPException(422, 'Invalid tool request')
    if body['name'] == 'contact_user':
        return {'output': contact.send(uid, owner, proof, body['arguments'])}
    return {'output': call(uid, body['name'], body['arguments'])}
