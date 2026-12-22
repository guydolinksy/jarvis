"""Explicit administrator sends through private connector MCP."""
import re
from uuid import uuid4

import httpx
from fastapi import HTTPException

from . import teams
from .auth import is_admin, issuer_settings
from .channels import PATTERNS, jabber_domain, premap_onboarding, scope, senders
from .core import cfg, db, now
from .invitations import sender_config, sender_ready


def can_send(uid, platform):
    if platform not in cfg.connectors_enabled or not sender_ready(platform):
        return False
    sso = issuer_settings()
    if not db.users.find_one({'_id': uid, 'org_id': cfg.org_id}, {'_id': 1}):
        return False
    query = {'user': uid, 'org': cfg.org_id, 'revision': sso['session_revision'],
             'administrator': True, 'expires': {'$gt': now()}}
    return bool(db.sessions.find_one(query, {'_id': 1}) and is_admin(uid, sso))


def send(uid, platform, args):
    if not can_send(uid, platform):
        raise HTTPException(403, 'Active administrator sign-in required')
    if not isinstance(args, dict):
        raise HTTPException(422, 'Invalid message')
    args = dict(args)
    config_id = args.pop('config_id', None)
    if config_id is not None and not isinstance(config_id, str):
        raise HTTPException(422, 'Invalid configuration')
    return submit(platform, args, config_id)


def submit(platform, args, config_id):
    if platform not in cfg.connectors_enabled or not sender_ready(platform):
        raise HTTPException(503, 'Connector sender unavailable')
    if (not isinstance(args, dict) or set(args) not in ({'recipient', 'text'}, {'recipient', 'text', 'thread'})
            or (platform == 'teams' and 'thread' in args)
            or not isinstance(args.get('thread', ''), str)
            or not 1 <= len(args.get('thread', 'onboarding').strip()) <= 1024
            or not isinstance(args['text'], str) or not args['text'].strip()
            or len(args['text']) > 4000 or not isinstance(args['recipient'], str)):
        raise HTTPException(422, 'Invalid message')
    recipient = teams.address(args['recipient']) if platform == 'teams' else args['recipient'].lower()
    if platform == 'jabber' and (len(recipient) > 512 or not re.fullmatch(PATTERNS['jabber'], recipient)
                                 or not jabber_domain(recipient.split('@')[1])):
        raise HTTPException(422, 'Expected a bare Jabber JID')
    matches = list(senders(platform, config_id))
    if not matches:
        raise HTTPException(403, 'Configuration unavailable')
    if len(matches) != 1:
        raise HTTPException(409, 'Multiple accounts available. Specify config_id.')
    (config_id, settings), = matches
    if (recipient == scope(platform, settings)[1]
            or platform == 'jabber' and recipient.split('@')[1] in settings.get('muc_domains', [])):
        raise HTTPException(403, 'Expected a direct recipient other than the service account')
    if platform == 'jabber' and args.get('thread') == 'onboarding':
        premap_onboarding(config_id, recipient)
    return call_sender(platform, config_id, dict(args, recipient=recipient))


def call_sender(platform, config_id, args):
    url, token, _ = sender_config(platform)
    tool = 'send_' + platform + '_message'
    request_id = uuid4().hex
    try:
        response = httpx.post(url, timeout=30, trust_env=False, follow_redirects=False, headers={
            'X-Jarvis-Config-Id': config_id,
            'Authorization': 'Bearer ' + token.get_secret_value(),
            'Accept': 'application/json, text/event-stream',
            'MCP-Protocol-Version': '2025-06-18'},
            json={'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/call',
                  'params': {'name': tool, 'arguments': args}})
        reply = response.raise_for_status().json()
        if reply['id'] != request_id or reply['result'].get('isError') or not reply['result']['content']:
            raise ValueError
        if platform == 'teams':
            content = reply['result']['content']
            if (not isinstance(content, list) or len(content) != 1 or content[0].get('type') != 'text'
                    or content[0].get('text') in ('failure', 'unconfirmed', None, '')):
                raise ValueError
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(502, 'Send unconfirmed. Do not retry automatically.') from None
    return {'status': 'submitted', 'delivery': 'unconfirmed'}
