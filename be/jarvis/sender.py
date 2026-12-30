"""Explicit administrator sends through private connector HTTP."""
import re

import httpx
from fastapi import HTTPException

from . import teams, telegram
from .auth import is_admin, issuer_settings
from .channels import PATTERNS, jabber_domain, premap_onboarding, scope, senders
from .core import cfg, db, now
from .invitations import sender_config, sender_ready
from .identity import directory_email


def can_send(uid, platform):
    if platform not in cfg.connectors_enabled or not sender_ready(platform):
        from .graph_accounts import sending_sites
        if platform != 'email' or not next(sending_sites(), None):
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
    if (not isinstance(args, dict) or set(args) not in ({'recipient', 'text'}, {'recipient', 'text', 'thread'})
            or (platform != 'jabber' and 'thread' in args)
            or not isinstance(args.get('thread', ''), str)
            or not 1 <= len(args.get('thread', 'onboarding').strip()) <= 1024
            or not isinstance(args['text'], str) or not args['text'].strip()
            or len(args['text']) > 4000 or not isinstance(args['recipient'], str)):
        raise HTTPException(422, 'Invalid message')
    recipient = teams.address(args['recipient']) if platform == 'teams' else args['recipient'].lower()
    if platform == 'jabber' and (len(recipient) > 512 or not re.fullmatch(PATTERNS['jabber'], recipient)
                                 or not jabber_domain(recipient.split('@')[1])):
        raise HTTPException(422, 'Expected a bare Jabber JID')
    if platform == 'email':
        from .graph_accounts import admin_message, sending_sites, site
        if config_id and site(config_id):
            return admin_message(config_id, recipient, args['text'])
        if config_id is None:
            if next(sending_sites(), None):
                raise HTTPException(409, 'Specify config_id when a Microsoft Graph sender is available.')
    if platform not in cfg.connectors_enabled or not sender_ready(platform):
        raise HTTPException(503, 'Connector sender unavailable')
    matches = list(senders(platform, config_id))
    if not matches:
        raise HTTPException(403, 'Configuration unavailable')
    if len(matches) != 1:
        raise HTTPException(409, 'Multiple accounts available. Specify config_id.')
    (config_id, settings), = matches
    if platform == 'telegram':
        account = settings['bot_id']
        row = db.channel_routes.find_one({'org': cfg.org_id, 'platform': platform, '_id': config_id})
        target = telegram.peers(row).get(recipient) if row and re.fullmatch(telegram.ID, recipient) else None
        if not target or not telegram.linked(config_id, account, target['uid'], directory_email(target['uid']),
                                             peer=recipient):
            raise HTTPException(403, 'Expected a linked Telegram recipient')
        args = dict(args, instance=telegram.INSTANCE, account=account)
    if (recipient == scope(platform, settings)[1]
            or platform == 'jabber' and recipient.split('@')[1] in settings.get('muc_domains', [])):
        raise HTTPException(403, 'Expected a direct recipient other than the service account')
    if platform == 'email':
        from .mail import contact
        return contact(config_id, recipient, args['text'])
    if platform == 'jabber' and args.get('thread') == 'onboarding':
        premap_onboarding(config_id, recipient)
    return call_sender(platform, config_id, dict(args, recipient=recipient))


def call_sender(platform, config_id, args):
    url = sender_config(platform)
    try:
        response = httpx.post(url + '/message', timeout=30, trust_env=False, follow_redirects=False,
                              headers={'X-Jarvis-Config-Id': config_id}, json=args)
        reply = response.json()
        if response.status_code == 200 and reply == {'status': 'failure'}:
            raise HTTPException(502, 'Connector rejected the message.')
        if response.status_code != 200 or reply != {'status': 'success'}:
            raise ValueError
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, 'Send unconfirmed. Do not retry automatically.') from None
    return {'status': 'submitted', 'delivery': 'unconfirmed'}
