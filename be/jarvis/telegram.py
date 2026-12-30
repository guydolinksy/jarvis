"""Telegram bot linking. Only Jarvis sign-in can supply the user's email."""
from datetime import timedelta
from http.client import HTTPException as HTTPError, HTTPSConnection
import hmac
import json
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from jarvis_common.codec import normalize_email, telegram_uid

from .auth import current
from .core import cfg, db, decrypt, digest, encrypt, mongo, now
from .identity import authenticated_uid, bound, policy_namespace, reserve

router = APIRouter()
INSTANCE = 'api.telegram.org'
ID = r'[1-9][0-9]{0,15}'
TTL = 300


def bot_id(token):
    if not re.fullmatch(ID + r':[A-Za-z0-9_-]{20,256}', token):
        raise HTTPException(422, 'Invalid Telegram bot token')
    return token.split(':', 1)[0]


def username(settings):
    # Telegram puts its token in the path. Avoid HTTP client URL logging and redirects.
    token = settings['token']
    account = bot_id(token)
    connection = HTTPSConnection(INSTANCE, timeout=8)
    try:
        connection.request('POST', '/bot' + token + '/getMe', body=b'')
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError
        data = json.loads(response.read(65536))
        result = data['result']
        if (data['ok'] is not True or result['is_bot'] is not True or str(result['id']) != account
                or not re.fullmatch('[A-Za-z0-9_]{5,32}', result['username'])):
            raise ValueError
        return result['username']
    except (HTTPError, OSError, KeyError, ValueError, TypeError):
        raise HTTPException(502, 'Telegram bot identity could not be verified') from None
    finally:
        connection.close()


def peers(row):
    return decrypt(row['identities'])['peers'] if row.get('identities') else {}


def linked(config_id, account, uid, email, session=None, *, peer=None):
    row = db.channel_routes.find_one({'org': cfg.org_id, 'platform': 'telegram', '_id': config_id},
                                     {'policy': 1, 'identities': 1}, session=session)
    policy = decrypt(row['policy']) if row else None
    if not policy or policy['account'] != account:
        return None
    matches = [key for key, item in peers(row).items() if item['uid'] == uid and item['email'] == email]
    namespace = policy_namespace(policy)
    if len(matches) == 1 and (peer is None or peer == matches[0]) and bound(uid, namespace, matches[0], session):
        return matches[0]
    return None


@router.get('/settings/telegram/links')
def links(user=Depends(current)):
    from .channels import connector_name
    if 'telegram' not in cfg.connectors_enabled:
        return {'configs': []}
    result = []
    for entry in db.channel_services.find({'org': cfg.org_id, 'platform': 'telegram'}).sort('_id', 1):
        account = decrypt(entry['settings'])['bot_id']
        peer = linked(entry['_id'], account, user['id'], normalize_email(user['email']))
        pending = None
        claim = db.telegram_links.find_one({'org': cfg.org_id, 'uid': user['id'], 'config_id': entry['_id'], 'attempts': {'$lt': 5},
                                            'expires': {'$gt': now()}, 'claim_id': {'$exists': True}})
        row = db.channel_routes.find_one({'org': cfg.org_id, 'platform': 'telegram', '_id': entry['_id']},
                                         {'since': 1}) if claim else None
        if claim and row and claim['account'] == digest(account, row['since']) and not peer:
            pending = dict(claim_id=claim['claim_id'], telegram_id=decrypt(claim['peer']))
        result.append(dict(config_id=entry['_id'], name=connector_name(entry), linked=bool(peer), pending=pending))
    return {'configs': result}


class LinkRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    config_id: str = Field(pattern='^[a-f0-9]{32}$')


@router.post('/settings/telegram/links')
def issue(data: LinkRequest, user=Depends(current)):
    from .channels import read_start, require_deployed, service_key
    require_deployed('telegram')
    key = service_key('telegram', data.config_id)
    entry = db.channel_services.find_one(key)
    if not entry:
        raise HTTPException(404, 'Telegram bot unavailable')
    settings = decrypt(entry['settings'])
    handle = username(settings)
    nonce = secrets.token_urlsafe(32)
    email = normalize_email(user['email'])

    def save(session):
        if not db.channel_services.find_one({**key, 'settings': entry['settings']}, session=session):
            raise HTTPException(409, 'Telegram configuration changed')
        row = db.channel_routes.find_one(key, session=session)
        if not row or decrypt(row['policy'])['account'] != settings['bot_id']:
            raise HTTPException(409, 'Telegram bot is starting. Try again shortly')
        # Establish the receive window before the user can send /start, even
        # if connector discovery has not run yet. Never reset a saved offset.
        read_start(row, session)
        # Serialize issuance against user deletion and concurrent link requests.
        owner = {'_id': user['id'], 'org_id': cfg.org_id}
        if not db.users.update_one(owner, {'$inc': {'telegram_link_version': 1}}, session=session).matched_count:
            raise HTTPException(401, 'Sign in required')
        scope = dict(org=cfg.org_id, config_id=data.config_id, uid=user['id'])
        db.telegram_links.delete_many(scope, session=session)
        db.telegram_links.insert_one(dict(scope, _id=digest(nonce), account=digest(settings['bot_id'], row['since']),
                                          email=encrypt(email), expires=now() + timedelta(seconds=TTL)), session=session)

    with mongo.start_session() as session:
        session.with_transaction(save)
    return dict(url=f'https://t.me/{handle}?start={nonce}', expires_in=TTL)


class Confirmation(LinkRequest):
    claim_id: str = Field(pattern='^[a-f0-9]{32}$')
    telegram_id: str = Field(pattern='^' + ID + '$')
    code: str = Field(pattern='^[0-9]{8}$')


def code_hash(claim_id, code):
    return hmac.digest(cfg.encryption_key.get_secret_value().encode(), (claim_id + code).encode(), 'sha256').hex()


def challenge(row, policy, data, session):
    """A forwarded link alone cannot authorize either account."""
    command = data.text.strip()
    start = re.fullmatch(r'/start ([A-Za-z0-9_-]{43})', command)
    if not start:
        if re.match(r'/start(?:@|\s|$)', command, re.IGNORECASE) and command != '/start':
            raise HTTPException(403, 'Invalid Telegram link')
        return None
    key = {'_id': digest(start[1]), 'org': cfg.org_id, 'config_id': row['_id'],
           'account': digest(policy['account'], row['since']), 'expires': {'$gt': now()},
           'claim_id': {'$exists': False}}
    code = f'{secrets.randbelow(100000000):08d}'
    claim = secrets.token_hex(16)
    result = db.telegram_links.update_one(key, {'$set': dict(claim_id=claim, peer=encrypt(data.sender),
        code_hash=code_hash(claim, code), attempts=0)}, session=session)
    if not result.matched_count:
        raise HTTPException(403, 'Invalid or expired Telegram link')
    return (f'Your Telegram ID is {data.sender}. Your {cfg.site_name} linking code is {code}. '
            'Enter it only in your own My Connections page if you requested this link. '
            'Never share it. Otherwise ignore this message.')


def save_peer(row, members, session):
    row['identities'] = encrypt(dict(binding_version=1, peers=members))
    db.channel_routes.update_one({'_id': row['_id'], 'org': cfg.org_id},
                                 {'$set': {'identities': row['identities']}}, session=session)


@router.post('/settings/telegram/links/confirm', status_code=204)
def confirm(data: Confirmation, user=Depends(current)):
    from .channels import require_deployed, service_key
    require_deployed('telegram')
    key = service_key('telegram', data.config_id)
    uid, email, peer = user['id'], normalize_email(user['email']), data.telegram_id

    def commit(session):
        entry = db.channel_services.find_one(key, session=session)
        row = db.channel_routes.find_one(key, session=session)
        if not entry or not row:
            return False
        policy = decrypt(row['policy'])
        if decrypt(entry['settings'])['bot_id'] != policy['account']:
            return False
        claim = db.telegram_links.find_one({'org': cfg.org_id, 'uid': uid, 'config_id': data.config_id,
            'account': digest(policy['account'], row['since']), 'expires': {'$gt': now()},
            'claim_id': data.claim_id, 'attempts': {'$lt': 5}}, session=session)
        if not claim or decrypt(claim['peer']) != peer or decrypt(claim['email']) != email:
            return False
        if not hmac.compare_digest(claim['code_hash'], code_hash(data.claim_id, data.code)):
            db.telegram_links.update_one({'_id': claim['_id']}, {'$inc': {'attempts': 1}}, session=session)
            return False
        owner = db.users.find_one({'_id': uid, 'org_id': cfg.org_id}, {'profile': 1}, session=session)
        if not owner or normalize_email(decrypt(owner['profile'])['email']) != email or authenticated_uid(email) != uid:
            return False
        members = peers(row)
        guest = telegram_uid(cfg.org_id, peer)
        if peer in members and members[peer]['uid'] != guest:
            raise HTTPException(409, 'Telegram account already linked')
        # A domain pairing cannot be changed by using another bot. Each bot
        # still requires its own proof before it can deliver domain messages.
        for other in db.channel_routes.find({'org': cfg.org_id, 'platform': 'telegram'},
                                            {'identities': 1}, session=session):
            for native, target in peers(other).items():
                if target.get('email') and ((native == peer) != (target['uid'] == uid)):
                    raise HTTPException(409, 'Conflicting Telegram account link')
        reserve(uid, 'telegram-domain', peer, session)
        reserve(uid, policy_namespace(policy), peer, session)
        members[peer] = dict(uid=uid, email=email, since=now().isoformat())
        save_peer(row, members, session)
        retire_guest(row, policy, peer, guest, session)
        db.telegram_links.delete_one({'_id': claim['_id']}, session=session)
        db.users.update_one({'_id': guest, 'org_id': cfg.org_id, 'primary_connection': data.config_id},
            {'$unset': {'primary_connection': '', 'primary_version': '', 'primary_peer': ''}}, session=session)
        return True

    with mongo.start_session() as session:
        if not session.with_transaction(commit):
            raise HTTPException(403, 'Invalid or expired Telegram confirmation')


def retire_guest(row, policy, peer, uid, session):
    """Fence this bot's old claims without touching other bots or either owner's history."""
    from . import invitations, primary
    from .channels import channel_key

    key = row['_id']
    db.telegram_keyboards.delete_many({'org': cfg.org_id, 'config_id': key, 'uid': uid}, session=session)
    db.channel_routes.update_one({'org': cfg.org_id, '_id': key}, {'$set': {'revision': secrets.token_hex(16)}},
                                 session=session)
    channel = channel_key(dict(policy, standalone=True), peer)
    db.channel_inbox.update_many({'org': cfg.org_id, 'config_id': key, 'channel': channel,
        '$or': [{'pending': True}, {'reply': {'$exists': True}}]},
        {'$set': {'pending': False, 'revoked': True},
         '$unset': {'payload': '', 'lease': '', 'reply': '', 'reply_ready': ''}}, session=session)
    for item in db.channel_inbox.find({'org': cfg.org_id, 'private_uid': uid, 'private_jobs.config_id': key},
                                      session=session):
        primary.save(item, [job for job in item['private_jobs'] if job['config_id'] != key], session)
    for job in db.onboarding_outbox.find({'org': cfg.org_id, 'service': key, 'uid': uid, 'state': {'$in': ['installing', 'queued']}},
                                         session=session):
        invitations.finish(job, 'telegram', 'failure', session)


def identify(row, policy, data, session):
    peer = data.sender
    namespace = policy_namespace(policy)
    members = peers(row)
    item = members.get(peer)
    if not item:
        uid = telegram_uid(cfg.org_id, peer)
        reserve(uid, namespace, peer, session)
        item = members[peer] = dict(uid=uid, email=None, since=data.occurred_at)
        save_peer(row, members, session)
    if not bound(item['uid'], namespace, peer, session):
        raise HTTPException(403, 'Telegram identity mismatch')
    return item
