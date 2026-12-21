"""Authenticated service-account intake and durable per-binding conversation routing."""
import hmac
import re
from typing import Literal
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from pymongo.write_concern import WriteConcern

from jarvis_common.mongo import ChannelInbox, ChannelRoute, ChannelService, DMChannel, Invitation

from .core import cfg, db, decrypt, digest, encrypt, events, mongo, now
from .auth import admin
from .enrollment import active, activity, directory
from . import invitations, invited, libre

router = APIRouter()
Platform = Literal["jabber", "slack", "mattermost"]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


def conversation_prompt(defaults, uid=None):
    personal = db.user_prompts.find_one({'_id': uid, 'org': cfg.org_id}) if uid else None
    prompt = decrypt(personal['prompt'] if personal else defaults['prompt'])
    prompt += ('\nUse the connect_platform tool to direct the user to secure setup. '
               'Never request or process passwords, tokens or credentials in chat. '
               'Use mining_status and enqueue_mining only for the signed-in user. '
               'Jabber history is imported locally through Alfred. Never request its upload token. '
               'Never send messages automatically or retry a send.')
    return prompt


class TurnHeld(Exception):
    """An uncertain execution requires reconciliation before advancing the chat."""


class TurnPending(Exception):
    pass


def dispatch_turn(chat, item, payload, route, lease):
    text = payload['text']
    if 'event' in item:
        text = f"[{item['platform']} · {payload['sender']}] {text}"
    owner = route['owner']
    seed = route['cid']
    cid = item['cid']
    mid = str(uuid5(NAMESPACE_URL, 'jarvis:dm:' + item['_id']))
    if 'event' in item:
        can_create = db.chat_choices.find_one({'_id': item['choice'], 'version': item['version'],
            'created_cid': {'$ne': cid}, 'active': True, 'present': True}, {'_id': 1})
    else:
        can_create = item['first'] and db.dm_channels.find_one({
            '_id': item['channel'], 'cid': cid, 'epoch': item['epoch'], 'awaiting_first': True}, {'_id': 1})
    if can_create:
        account = active(route['uid'])
        if not account or account['owner'] != owner:
            raise ValueError('Inactive owner')
        defaults = dict(model=cfg.librechat_model, endpoint='LiteLLM', endpointType='custom',
                        promptPrefix=conversation_prompt(account, route['uid']), mcpServers=['workspace'])

    def prepare(session):
        user = chat.users.find_one({'_id': ObjectId(owner), 'provider': 'openid'},
                                   {'openidId': 1, 'tenantId': 1}, session=session)
        if not user or not user.get('openidId') or digest(cfg.org_id, cfg.oidc_issuer, user.get('openidId')) != route['uid']:
            raise ValueError('Identity changed')
        if chat.users.count_documents({'provider': 'openid', 'openidId': user['openidId']},
                                      limit=2, session=session) != 1:
            raise ValueError('Ambiguous owner')
        subject = user['openidId']
        selector = {'conversationId': cid, 'user': owner, 'tenantId': user.get('tenantId')}
        existing = chat.conversations.find_one(selector, {'isArchived': 1, 'endpoint': 1,
            'model': 1, 'endpointType': 1, 'promptPrefix': 1}, session=session)
        if ((existing and existing.get('isArchived')) or
                chat.conversations.find_one({'conversationId': cid, '$nor': [selector]},
                                            {'_id': 1}, session=session)):
            raise TurnHeld
        if 'turn_parent' in item:
            # Never resubmit an uncertain native POST, including a legacy bridge job.
            if not existing or not item.get('submitted_at'):
                raise TurnHeld
            parent = item['turn_parent']
            if item['turn_hash'] != digest(owner, subject, cid, mid, parent, text):
                raise TurnHeld
            user_turn = chat.messages.find_one({**selector, 'messageId': mid,
                'parentMessageId': parent, 'isCreatedByUser': True}, {'text': 1}, session=session)
            replies = list(chat.messages.find({**selector, 'parentMessageId': mid,
                'isCreatedByUser': False}, {'messageId': 1, 'error': 1, 'cancelled': 1,
                'unfinished': 1, 'text': 1, 'content': 1}, session=session).limit(2))
            if (len(replies) > 1 or (user_turn and user_turn.get('text') != text)
                    or chat.messages.find_one({**selector, 'parentMessageId': parent,
                        'messageId': {'$ne': mid}}, {'_id': 1}, session=session)):
                raise TurnHeld
            if user_turn and replies:
                reply = replies[0]
                if reply.get('error') or reply.get('cancelled'):
                    raise TurnHeld
                if not reply.get('unfinished') and (reply.get('text') or reply.get('content')):
                    return None
            if now() - item['submitted_at'] > timedelta(minutes=15):
                raise TurnHeld
            raise TurnPending
        if not existing:
            if cid == seed or not can_create:
                raise ValueError('Mapped conversation deleted')
            instant = now()
            chat.conversations.insert_one(dict(selector, **defaults, title=item['platform'].capitalize() + ' conversation',
                createdAt=instant, updatedAt=instant, isArchived=False, messages=[]), session=session)
            existing = defaults
        if (existing.get('endpoint') != 'LiteLLM' or existing.get('endpointType') != 'custom'
                or not existing.get('model') or not existing.get('promptPrefix')):
            raise TurnHeld
        messages = list(chat.messages.find(selector, {'messageId': 1, 'parentMessageId': 1},
                                           session=session))
        ids = {m['messageId'] for m in messages}
        if mid in ids:
            # An older worker may already have written this user message.
            raise TurnHeld
        heads = ids - {m.get('parentMessageId') for m in messages}
        if (not messages and not can_create) or (messages and len(heads) != 1):
            raise ValueError('Ambiguous conversation branch')
        root = '00000000-0000-0000-0000-000000000000'
        parent = cursor = next(iter(heads), root)
        parents = {m['messageId']: m.get('parentMessageId') for m in messages}
        if len(parents) != len(messages):
            raise TurnHeld
        while cursor != root:
            if not cursor or cursor not in parents:
                raise TurnHeld
            cursor = parents.pop(cursor)
        if parents:
            raise TurnHeld
        return subject, parent, existing

    with chat.client.start_session() as session:
        prepared = session.with_transaction(prepare, write_concern=WriteConcern('majority'))
    if prepared is None:
        return
    subject, parent, conversation = prepared
    # Wait for native key synchronization before committing a chat attempt.
    ready = db.credential_sync.find_one({'_id': route['uid'], 'org': cfg.org_id,
        'status': 'ready', 'confirmed_until': {'$gt': now()}}, {'target': 1})
    if not ready or not ready.get('target') or decrypt(ready['target']) != {
            'owner_id': owner, 'subject': subject, 'endpoint': 'LiteLLM'}:
        raise TurnPending
    headers = libre.authorization(owner, subject, 'chat')
    # Recheck the current grant after the network round trip.
    if 'event' in item:
        row = db.channel_routes.find_one({'_id': service_key(item['platform'])})
        current = invited.target(item, row, eligible)
    else:
        current = delivery_target(item, payload['sender'])
    if current != route:
        raise TurnPending
    body = dict(conversationId=cid, parentMessageId=parent, messageId=mid,
                overrideUserMessageId=mid, clientRequestId=mid, text=text, sender='User',
                isCreatedByUser=True, endpoint='LiteLLM', endpointType='custom',
                model=conversation['model'], promptPrefix=conversation['promptPrefix'],
                ephemeralAgent={'mcp': ['workspace-inbound']}, clientTimestamp=now().isoformat())
    # A majority receipt precedes the single non-idempotent request. All later
    # attempts reconcile persisted owner-scoped messages, even after a timeout.
    saved = db.channel_inbox.with_options(write_concern=WriteConcern('majority')).update_one(
        {**lease, 'pending': True, 'due': {'$gt': now()}, 'turn_parent': {'$exists': False}},
        {'$set': {'turn_parent': parent, 'submitted_at': now(),
                  'turn_hash': digest(owner, subject, cid, mid, parent, text)}})
    if not saved.matched_count:
        raise TurnPending
    with httpx.stream('POST', cfg.librechat_api_url + '/api/agents/chat/LiteLLM',
                      json=body, headers=headers, timeout=120, trust_env=False,
                      follow_redirects=False) as response:
        if 400 <= response.status_code < 500:
            raise TurnHeld
        for _ in response.iter_bytes():
            pass
    raise TurnPending


class Integration(Strict):
    enabled: bool
    receive_enabled: bool = False


class Cisco(Integration):
    jid: str = Field(max_length=512)
    host: str = Field(pattern=r'^[a-zA-Z0-9.-]{1,253}$')
    password: SecretStr | None = Field(default=None, max_length=8192)
    muc_domains: list[str] = Field(default_factory=list, max_length=1000)
    allowed_recipients: list[str] = Field(max_length=1000)


class Slack(Integration):
    team_id: str = Field(pattern='^T[A-Z0-9]{1,63}$')
    user_id: str = Field(pattern='^[UW][A-Z0-9]{1,63}$')
    token: SecretStr | None = Field(default=None, max_length=8192)


class Mattermost(Integration):
    user_id: str = Field(pattern='^[a-z0-9]{26}$')
    base_url: str
    token: SecretStr | None = Field(default=None, max_length=8192)


MODELS = {'jabber': Cisco, 'slack': Slack, 'mattermost': Mattermost}
PATTERNS = {'jabber': r'[a-z0-9._+-]+@[a-z0-9.-]+', 'slack': r'[UW][A-Z0-9]{1,63}',
            'mattermost': r'[a-z0-9]{26}'}


def service_key(platform):
    return digest(cfg.org_id, platform)


def scope(platform, settings):
    if platform == 'jabber':
        return settings['host'].lower(), settings['jid'].lower()
    return settings.get('team_id') or settings['base_url'], settings['user_id']


def trusted(platform, settings):
    if platform == 'jabber':
        host, jid = scope(platform, settings)
        return jid.split('@')[-1] + '=' + host in cfg.jabber_hosts
    if platform == 'mattermost':
        return bool(cfg.mattermost_url and settings['base_url'] == cfg.mattermost_url)
    return True


def enabled_sender():
    row = db.channel_services.find_one({'_id': service_key('jabber')})
    settings = decrypt(row['settings']) if row else {}
    if not settings.get('enabled') or not trusted('jabber', settings):
        raise HTTPException(403, 'Jabber sender disabled')
    return settings


@router.get('/settings/{platform}')
def read_settings(platform: Platform, user=Depends(admin)):
    row = db.channel_services.find_one({'_id': service_key(platform)})
    if not row:
        empty = {'jabber': dict(jid='', host='', allowed_recipients=[], muc_domains=[]),
                 'slack': dict(team_id='', user_id=''), 'mattermost': dict(base_url=cfg.mattermost_url or '', user_id='')}
        return dict(empty[platform], configured=False, enabled=False, receive_enabled=False)
    settings = decrypt(row['settings'])
    settings.pop('include_private_pairs', None)
    settings.pop('group_id', None)
    if platform == 'jabber':
        settings.setdefault('muc_domains', [])
    settings.pop('identity_claim', None)
    settings.pop('token', None)
    settings.pop('password', None)
    return dict(settings, configured=True)


@router.put('/settings/{platform}', status_code=204)
def save(platform: Platform, data: Cisco | Slack | Mattermost, user=Depends(admin)):
    if not isinstance(data, MODELS[platform]):
        raise HTTPException(422, 'Wrong service configuration')
    values = data.model_dump(exclude={'token', 'password'})
    if not trusted(platform, values):
        raise HTTPException(422, 'Unapproved service endpoint')
    instance, account = scope(platform, values)
    if platform == 'jabber':
        label = r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
        if any(len(domain) > 253 or not all(re.fullmatch(label, part) for part in domain.split('.'))
               for domain in data.muc_domains):
            raise HTTPException(422, 'Invalid Jabber room domain')
        values['muc_domains'] = sorted({domain.lower() for domain in data.muc_domains})
        if (any(len(j) > 512 or not re.fullmatch(PATTERNS['jabber'], j.lower())
                for j in [account, *data.allowed_recipients])
                or account in {j.lower() for j in data.allowed_recipients}):
            raise HTTPException(422, 'Invalid Jabber account or recipient')
    key = {'_id': service_key(platform)}
    credential = 'password' if platform == 'jabber' else 'token'
    secret = getattr(data, credential)

    def persist(session):
        existing = db.channel_services.find_one(key, session=session)
        old = decrypt(existing['settings']) if existing else None
        same = old and scope(platform, old) == (instance, account)
        if not secret and not same:
            raise HTTPException(422, 'Supply a dedicated service credential')
        values[credential] = secret.get_secret_value() if secret else old[credential]
        db.channel_services.replace_one(key, ChannelService(_id=key['_id'], settings=encrypt(values)), upsert=True, session=session)
        route = db.channel_routes.find_one(key, session=session)
        policy = dict(platform=platform, instance=instance, account=account,
                      receive=data.enabled and data.receive_enabled,
                      issuer=cfg.oidc_issuer)
        prior = decrypt(route['policy']) if route else {}
        # Room trust changes must not reset unrelated direct conversations.
        prior.pop('muc_domains', None)
        prior.pop('group', None)
        unchanged = prior == policy
        if platform == 'jabber':
            policy['muc_domains'] = values['muc_domains']
            invited.revoke_untrusted(policy, session)
        if unchanged:
            db.channel_routes.update_one(key, {'$set': {'revision': uuid4().hex, 'policy': encrypt(policy)},
                                                '$unset': {'private_pairs_since': ''}}, session=session)
        else:
            db.channel_routes.replace_one(key, ChannelRoute(_id=key['_id'], org=cfg.org_id,
                policy=encrypt(policy), revision=uuid4().hex, since=now().isoformat(),
                routes=encrypt({}), cursor_hash=digest(None)), upsert=True, session=session)

    with mongo.start_session() as session:
        session.with_transaction(persist)


@router.delete('/settings/{platform}', status_code=204)
def remove(platform: Platform, user=Depends(admin)):
    key = {'_id': service_key(platform)}
    with mongo.start_session() as session, session.start_transaction():
        db.channel_services.delete_one(key, session=session)
        db.channel_routes.delete_one(key, session=session)


def mapped(row, addresses):
    if not row.get('identities_until') or row['identities_until'] <= now():
        return {}
    snapshot = decrypt(row['identities'])
    return {peer: item for peer, item in snapshot['peers'].items()
            if addresses.get(item['uid']) == item['email']}


def eligible(policy, session=None, row=None, addresses=None):
    if not policy['receive'] or policy['issuer'] != cfg.oidc_issuer:
        return {}
    if row is None:
        row = db.channel_routes.find_one({'_id': service_key(policy['platform'])}, session=session)
        if not row or decrypt(row['policy']) != policy:
            return {}
    identities = mapped(row, directory(session) if addresses is None else addresses)
    by_uid = {item['uid']: (peer, item['since']) for peer, item in identities.items()}
    result = {}
    for binding in db.onboarding.find({'org': cfg.org_id, 'issuer': policy['issuer'],
                                       'verified_until': {'$gt': now()}}, session=session):
        uid = binding['uid']
        if binding['_id'] == uid and uid in by_uid:
            peer, since = by_uid[uid]
            result[peer] = dict(uid=uid, owner=binding['owner'],
                                cid=binding['url'].rsplit('/', 1)[-1], verified=since)
    return result


def refresh(platform, session, addresses=None):
    key = {'_id': service_key(platform)}
    row = db.channel_routes.find_one(key, session=session)
    if not row:
        raise HTTPException(403, 'Service disabled')
    policy = decrypt(row['policy'])
    previous = decrypt(row['routes'])
    routes = {}
    # Outbound eligibility is independent of receiving. Intake and delivery
    # still require the live receive policy.
    for sender, identity in eligible(dict(policy, receive=True), session, row, addresses).items():
        prior = previous.get(sender)
        if prior and all(prior.get(k) == identity[k] for k in ('uid', 'owner', 'cid', 'verified')):
            prior.pop('group', None)
            routes[sender] = prior
        else:
            since = max(row['since'], identity['verified'])
            routes[sender] = dict(identity, since=since, epoch=uuid4().hex)
    if routes != previous:
        row.update(routes=encrypt(routes), revision=uuid4().hex)
        db.channel_routes.replace_one(key, row, session=session)
    return row, policy, routes


def service(platform: Platform, bearer: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
    token = cfg.jabber_config_token if platform == 'jabber' else cfg.worker_tokens.get(platform)
    if not token or not hmac.compare_digest(token.get_secret_value().encode(), bearer.credentials.encode()):
        raise HTTPException(403, 'Untrusted connector')
    return platform


class Identity(Strict):
    uid: str
    member_id: str = Field(min_length=1, max_length=512)


class IdentitySnapshot(Strict):
    revision: str
    instance: str
    account: str
    identities: list[Identity]


def configuration(platform, update=None):
    def read(session):
        key = {'_id': service_key(platform)}
        entry = db.channel_services.find_one(key, session=session)
        settings = decrypt(entry['settings']) if entry else {}
        if not settings.get('enabled') or not trusted(platform, settings):
            raise HTTPException(403, 'Service disabled')
        row = db.channel_routes.find_one(key, session=session)
        if not row:
            raise HTTPException(403, 'Missing service policy')
        policy = decrypt(row['policy'])
        if (policy['issuer'] != cfg.oidc_issuer or policy['platform'] != platform
                or scope(platform, settings) != (policy['instance'], policy['account'])):
            raise HTTPException(403, 'Service scope changed')
        addresses = directory(session)
        fingerprint = digest(cfg.org_id, cfg.oidc_issuer, addresses)
        stored = decrypt(row['identities']) if row.get('identities') else {}
        changed = stored.get('directory') != fingerprint
        previous = mapped(row, addresses)
        peers = previous
        if update is not None:
            if (changed or update.revision != row['revision'] or update.instance != policy['instance']
                    or update.account != policy['account']):
                raise HTTPException(409, 'Refresh service configuration')
            peers, seen = {}, set()
            stamp = now().isoformat()
            for item in update.identities:
                uid, peer = item.uid, item.member_id
                if (uid not in addresses or uid in seen or peer in peers or peer == policy['account']
                        or not re.fullmatch(PATTERNS[platform], peer)
                        or (platform == 'jabber' and peer.split('@')[-1] in policy.get('muc_domains', []))):
                    raise HTTPException(422, 'Invalid or ambiguous connector identity')
                seen.add(uid)
                old = previous.get(peer)
                peers[peer] = dict(uid=uid, email=addresses[uid],
                                   since=old['since'] if old and old['uid'] == uid else stamp)
            row['identities_until'] = now() + timedelta(seconds=180)
        if changed or update is not None:
            if changed or peers != stored.get('peers'):
                row['revision'] = uuid4().hex
            row['identities'] = encrypt(dict(directory=fingerprint, peers=peers))
            row.pop('claim', None)
            db.channel_routes.replace_one(key, row, session=session)
        row, policy, routes = refresh(platform, session, addresses)
        for field in ('include_private_pairs', 'group_id', 'identity_claim'):
            settings.pop(field, None)
        settings['instance'] = policy['instance']
        settings['directory'] = [dict(uid=uid, email=email) for uid, email in sorted(addresses.items())]
        settings['group_channels'] = invited.known(policy, session)
        if platform == 'jabber':
            settings['muc_domains'] = policy.get('muc_domains', [])
            settings['rooms'] = settings['group_channels']
        return dict(settings, revision=row['revision'], allowed_senders=list(routes),
                    receive_since=row['since'], sender_since={k: v['since'] for k, v in routes.items()},
                    cursor=decrypt(row['cursor']) if row.get('cursor') else None)

    with mongo.start_session() as session:
        return session.with_transaction(read)


@router.get('/internal/{platform}')
def internal(platform=Depends(service)):
    return configuration(platform)


@router.post('/internal/{platform}/identities')
def identities(data: IdentitySnapshot, platform=Depends(service)):
    return configuration(platform, data)


class Channel(Strict):
    channel_type: Literal['D', 'group'] = 'D'
    instance: str | None = Field(default=None, max_length=2048)
    members: list[str] | None = Field(default=None, max_length=10000)
    name: str = Field(default='', max_length=512)
    revision: str
    sender: str | None = Field(default=None, max_length=512)
    channel_id: str = Field(min_length=1, max_length=512)


class Inbound(Channel):
    sender: str = Field(min_length=1, max_length=512)
    occurred_at: str | None = Field(default=None, max_length=64)
    message_id: str = Field(min_length=1, max_length=512)
    text: str = Field(min_length=1, max_length=100000)
    thread: str | None = Field(default=None, max_length=1024)


class Cursor(Strict):
    channel_type: Literal['D', 'group'] = 'D'
    instance: str | None = Field(default=None, max_length=2048)
    revision: str
    channel_id: str | None = Field(default=None, max_length=512)
    previous: str | None = Field(max_length=4096)
    cursor: str = Field(min_length=1, max_length=4096)


def channel_key(policy, channel):
    return digest(cfg.org_id, policy['issuer'], policy['platform'], policy['instance'], policy['account'], channel)


def lookup(platform, policy, channel, sender, route, session, channel_type='D'):
    if ((platform == 'jabber' and channel != sender)
            or (platform == 'slack' and not re.fullmatch(r'D[A-Z0-9]{1,63}', channel))
            or (platform == 'mattermost' and not re.fullmatch(r'[a-z0-9]{26}', channel))):
        raise HTTPException(422, 'Invalid direct channel')
    key = {'_id': channel_key(policy, channel)}
    old = db.dm_channels.find_one(key, session=session)
    if old and (old['sender'] != digest(sender) or old.get('channel_type', 'D') != channel_type):
        raise HTTPException(403, 'Channel peer changed')
    if old and route is None:
        return old
    if old:
        target = decrypt(old['target'])
        if all(target[k] == route[k] for k in ('uid', 'owner', 'cid')):
            if 'group' in target:
                target.pop('group')
                db.dm_channels.update_one(key, {'$set': {'target': encrypt(target)}}, session=session)
            return old
    return None


def bind(policy, channel, sender, route, session, onboarding=False, channel_type='D'):
    key = channel_key(policy, channel)
    link = lookup(policy['platform'], policy, channel, sender, route, session, channel_type)
    if link:
        if onboarding and link['cid'] != route['cid']:
            raise HTTPException(409, 'This channel already has a different chat')
        if link['epoch'] != route['epoch']:
            db.dm_channels.update_one({'_id': key}, {'$set': {
                'epoch': route['epoch'], 'target': encrypt(route)}}, session=session)
        return link['cid'], link.get('awaiting_first', False)
    cid = route['cid'] if onboarding else str(uuid5(
        NAMESPACE_URL, 'jarvis:channel:' + digest(key, route['epoch'], route['owner'])))
    db.dm_channels.replace_one({'_id': key}, DMChannel(_id=key, sender=digest(sender), epoch=route['epoch'], channel_type=channel_type,
        cid=cid, target=encrypt(route), awaiting_first=not onboarding), upsert=True, session=session)
    return cid, not onboarding


def premap_onboarding(recipient):
    def prepare(session):
        row, policy, routes = refresh('jabber', session)
        route = routes.get(recipient)
        if not route:
            raise HTTPException(403, 'No verified onboarding destination')
        bind(policy, recipient, recipient, route, session, onboarding=True)

    with mongo.start_session() as session:
        session.with_transaction(prepare)


def transact(platform, data, action):
    def persist(session):
        row, policy, routes = refresh(platform, session)
        if row['revision'] != data.revision:
            return None  # Commit the refreshed revision before rejecting stale buffered traffic.
        entry = db.channel_services.find_one({'_id': service_key(platform)}, session=session)
        if not entry or not trusted(platform, decrypt(entry['settings'])) or not policy['receive']:
            raise HTTPException(403, 'Receiving disabled')
        if data.instance is not None and data.instance != policy['instance']:
            raise HTTPException(403, 'Wrong service instance')
        if data.channel_type == 'group':
            if data.instance != policy['instance'] or not data.channel_id:
                raise HTTPException(422, 'Missing group scope')
            if not invited.trusted_room(policy, data.channel_id):
                raise HTTPException(403, 'Untrusted room domain')
        elif isinstance(data, Channel):
            if (not data.sender or data.instance != policy['instance'] or not data.members
                    or len(data.members) != 2 or set(data.members) != {policy['account'], data.sender}):
                raise HTTPException(403, 'Invalid direct membership')
        return action(session, row, policy, routes)

    with mongo.start_session() as session:
        try:
            result = session.with_transaction(persist)
        except DuplicateKeyError:
            result = session.with_transaction(persist)
    if result is None:
        raise HTTPException(409, 'Refresh service configuration')
    return result


@router.post('/internal/{platform}/channels')
def channels(data: Channel, platform=Depends(service)):
    def persist(session, row, policy, routes):
        if data.channel_type == 'group':
            return invited.discover(data, row, policy, routes, channel_key(policy, data.channel_id), session)
        route = routes.get(data.sender)
        if not route:
            raise HTTPException(403, 'Unverified sender')
        lookup(platform, policy, data.channel_id, data.sender, route, session, data.channel_type)
        offset = db.dm_offsets.find_one({'_id': channel_key(policy, data.channel_id),
                                         'epoch': route['epoch']}, session=session)
        since = route['since']
        return dict(since=since, cursor=decrypt(offset['cursor']) if offset else None)
    return transact(platform, data, persist)


@router.post('/internal/{platform}/cursor', status_code=204)
def cursor(data: Cursor, platform=Depends(service)):
    def advance(session, row, policy, routes):
        if data.channel_type == 'group':
            collection = db.invited_rooms
            selector = {'_id': channel_key(policy, data.channel_id), 'activation': row['since'],
                        'joined': True, 'expires': {'$gt': now()}}
        elif platform == 'jabber':
            collection = db.channel_routes
            selector = {'_id': row['_id'], 'revision': data.revision}
        else:
            collection = db.dm_offsets
            key = channel_key(policy, data.channel_id)
            link = db.dm_channels.find_one({'_id': key}, session=session)
            if not link or link['epoch'] not in {v['epoch'] for v in routes.values()}:
                raise HTTPException(409, 'Channel not mapped')
            selector = {'_id': key, 'epoch': link['epoch']}
            if data.previous is None:
                old = collection.find_one({'_id': key}, session=session)
                if not old or old['epoch'] != link['epoch']:
                    collection.replace_one({'_id': key}, dict(selector, cursor=encrypt(data.cursor),
                        cursor_hash=digest(data.cursor)), upsert=True, session=session)
                    return True
        selector['cursor_hash'] = digest(data.previous)
        result = collection.update_one(selector, {'$set': {
            'cursor': encrypt(data.cursor), 'cursor_hash': digest(data.cursor)}}, session=session)
        if not result.matched_count:
            raise HTTPException(409, 'Refresh archive cursor')
        return True
    transact(platform, data, advance)


@router.post('/internal/{platform}/inbound')
def inbound(data: Inbound, platform=Depends(service)):
    if not data.text.strip():
        raise HTTPException(422, 'Empty message')

    def accept(session, row, policy, routes):
        channel = channel_key(policy, data.channel_id)
        if data.channel_type == 'group':
            if data.sender not in mapped(row, directory(session)):
                raise HTTPException(403, 'Unverified group sender')
            result = invited.accept(data, row, policy, routes, channel, session)
            if result['status'] != 'duplicate' and data.sender in routes:
                activity(routes[data.sender]['uid'], session, datetime.fromisoformat(data.occurred_at))
            return result
        route = routes.get(data.sender)
        if not route:
            raise HTTPException(403, 'Unverified sender')
        lookup(platform, policy, data.channel_id, data.sender, route, session, data.channel_type)
        key = digest(channel, data.message_id)
        if db.channel_inbox.find_one({'_id': key}, {'_id': 1}, session=session):
            return {'status': 'duplicate'}
        activity(route['uid'], session)
        cid, first = bind(policy, data.channel_id, data.sender, route, session, channel_type=data.channel_type)
        sequence = db.dm_sequences.find_one_and_update({'_id': cid}, {'$inc': {'seq': 1}},
            upsert=True, return_document=ReturnDocument.AFTER, session=session)
        body = dict(text=data.text, sender=data.sender, thread=data.thread, message_id=data.message_id)
        db.channel_inbox.insert_one(ChannelInbox(_id=key, org=cfg.org_id, platform=platform,
            channel=channel, epoch=route['epoch'], cid=cid, first=first, sequence=sequence['seq'],
            created=now(), due=now(), pending=True, payload=encrypt(body)), session=session)
        return {'status': 'accepted'}
    return transact(platform, data, accept)


def delivery_target(item, sender):
    row = db.channel_routes.find_one({'_id': service_key(item['platform'])})
    if not row:
        return None
    if item.get('private_since'):
        return None
    policy = decrypt(row['policy'])
    route = decrypt(row['routes']).get(sender)
    if not route or route['epoch'] != item['epoch']:
        return None
    current = eligible(policy).get(sender)
    if not current or any(current[k] != route[k] for k in ('uid', 'owner', 'cid')):
        return None
    link = db.dm_channels.find_one({'_id': item['channel'], 'epoch': item['epoch'],
                                    'cid': item['cid'], 'sender': digest(sender)})
    if not link or decrypt(link['target']) != route:
        return None
    return route


def deliver(chat):
    # A blocked conversation must not hold up other channels.
    pending = {'org': cfg.org_id, 'pending': True}
    heads = db.channel_inbox.aggregate([
        {'$match': pending}, {'$sort': {'cid': 1, 'sequence': 1}},
        {'$group': {'_id': '$cid',
                    'key': {'$first': '$_id'}, 'due': {'$first': '$due'}, 'held': {'$first': '$held'}}},
        {'$match': {'due': {'$lte': now()}, 'held': {'$ne': True}}}, {'$sort': {'due': 1}}, {'$limit': 100}])
    for head in heads:
        lease = uuid4().hex
        item = db.channel_inbox.find_one_and_update(
            {**pending, '_id': head['key'], 'held': {'$ne': True}, 'due': {'$lte': now()}},
            {'$set': {'due': now() + timedelta(minutes=5), 'lease': lease}})
        if not item:
            continue
        selector = {'_id': item['_id'], 'lease': lease}
        try:
            if 'event' in item:
                row = db.channel_routes.find_one({'_id': service_key(item['platform'])})
                route = invited.target(item, row, eligible)
                if route:
                    event = db.group_events.find_one({'_id': item['event']})
                    dispatch_turn(chat, item, decrypt(event['payload']), route, selector)
                    db.chat_choices.update_one({'_id': item['choice'], 'version': item['version']},
                                               {'$set': {'created_cid': item['cid']}})
                invited.finish(item, selector, bool(route))
                continue
            payload = decrypt(item['payload'])
            route = delivery_target(item, payload['sender'])
            if route:
                dispatch_turn(chat, item, payload, route, selector)
                if item['first']:
                    db.dm_channels.update_one({'_id': item['channel'], 'cid': item['cid']},
                                              {'$set': {'awaiting_first': False}})
            outcome = {'delivered': now()} if route else {'revoked': True}
            db.channel_inbox.update_one(selector, {
                '$set': dict(outcome, pending=False), '$unset': {'payload': '', 'lease': ''}})
        except TurnHeld:
            events.add(1, {'operation': 'channel_turn_held'})
            db.channel_inbox.update_one(selector, {'$set': {'held': True}, '$unset': {'lease': ''}})
        except TurnPending:
            db.channel_inbox.update_one(selector, {'$set': {'due': now() + timedelta(seconds=5)},
                                                   '$unset': {'lease': ''}})
        except Exception:
            events.add(1, {'operation': 'channel_delivery_deferred'})
            db.channel_inbox.update_one(selector, {'$set': {'due': now() + timedelta(seconds=30)}})


class OnboardingMessage(Strict):
    recipient: str = Field(min_length=1, max_length=512)
    text: str = Field(min_length=1, max_length=4000)


class Grant(Strict):
    recipient: str | None = Field(default=None, min_length=1, max_length=512)
    revision: str
    channel_id: str = Field(min_length=1, max_length=512)


def outbound_routes(platform, session, revision=None):
    entry = db.channel_services.find_one({'_id': service_key(platform)}, session=session)
    settings = decrypt(entry['settings']) if entry else {}
    if not settings.get('enabled') or not trusted(platform, settings):
        raise HTTPException(403, 'Service disabled')
    row, policy, routes = refresh(platform, session)
    if revision is not None and row['revision'] != revision:
        raise HTTPException(409, 'Refresh service configuration')
    return row, policy, routes


@router.post('/settings/{platform}/onboard', status_code=202)
def onboard(platform: Platform, data: OnboardingMessage, user=Depends(admin)):
    if not data.text.strip():
        raise HTTPException(422, 'Empty onboarding message')
    if platform == 'jabber':
        from .jabber import submit
        submit(dict(recipient=data.recipient.lower(), text=data.text, thread='onboarding'))
        return {'status': 'accepted'}

    def queue(session):
        row, policy, routes = outbound_routes(platform, session)
        route = routes.get(data.recipient)
        if not route or platform not in cfg.worker_tokens:
            raise HTTPException(403, 'No verified onboarding recipient')
        db.onboarding_outbox.insert_one(Invitation(
            _id=uuid4().hex, service=service_key(platform), revision=row['revision'],
            org=cfg.org_id, issuer=cfg.oidc_issuer, uid=route['uid'],
            created=now(), expires=now() + timedelta(minutes=10), state='queued',
            recipient=encrypt(data.recipient), body=encrypt(data.text), epoch=route['epoch']),
            session=session)

    with mongo.start_session() as session:
        session.with_transaction(queue)
    return {'status': 'accepted'}


@router.get('/internal/{platform}/outbound')
def claim_outbound(revision: str, platform=Depends(service)):
    if platform == 'jabber':
        raise HTTPException(404, 'Use the dedicated Jabber sender')

    def claim(session):
        row, _, routes = outbound_routes(platform, session, revision)
        verified = [item['uid'] for item in mapped(row, directory(session)).values()]
        job = db.onboarding_outbox.find_one_and_update(
            {'service': service_key(platform),
             '$or': [{'revision': revision}, {'org': cfg.org_id, 'issuer': cfg.oidc_issuer,
                                              'uid': {'$in': verified}, 'configuration': {'$exists': True}}],
             'state': 'queued', 'expires': {'$gt': now()}},
            {'$set': {'state': 'claimed', 'revision': revision}, '$unset': {'body': ''}},
            sort=[('created', 1)], session=session)
        if not job:
            return None
        if 'configuration' in job:
            if not invitations.valid(job, platform, session):
                return None
            return dict(id=job['_id'], email=decrypt(job['email']), text=decrypt(job['body']))
        recipient = decrypt(job['recipient'])
        if routes.get(recipient, {}).get('epoch') != job['epoch']:
            return None
        return dict(id=job['_id'], recipient=recipient, text=decrypt(job['body']))

    with mongo.start_session() as session:
        return session.with_transaction(claim) or Response(status_code=204)


@router.post('/internal/{platform}/outbound/{job_id}', status_code=204)
def grant_outbound(job_id: str, data: Grant, platform=Depends(service)):
    def grant(session):
        row, policy, routes = outbound_routes(platform, session, data.revision)
        job = db.onboarding_outbox.find_one_and_delete(
            {'_id': job_id, 'service': service_key(platform), 'revision': data.revision,
             'state': 'claimed', 'expires': {'$gt': now()}}, session=session)
        if not job:
            raise HTTPException(409, 'Expired or consumed send grant')
        if 'configuration' in job:
            if not invitations.prepare(job, platform, row, policy, routes, data, session):
                raise HTTPException(403, 'Recipient no longer eligible')
            return
        peer = decrypt(job['recipient'])
        route = routes.get(peer)
        if data.recipient not in (None, peer) or not route or route['epoch'] != job['epoch']:
            raise HTTPException(403, 'Recipient no longer eligible')
        bind(policy, data.channel_id, peer, route, session, onboarding=True)

    with mongo.start_session() as session:
        session.with_transaction(grant)
