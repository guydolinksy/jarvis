"""Authenticated service-account intake and durable per-binding conversation routing."""
import hashlib
import hmac
import re
from typing import Annotated, Literal
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from pymongo.write_concern import WriteConcern

from jarvis_common.connector_credentials import seal
from jarvis_common.mongo import ChannelInbox, ChannelRoute, ChannelService, DMChannel, Invitation

from .core import HOST_LABEL, cfg, db, decrypt, digest, encrypt, events, mongo, now
from .auth import admin
from .enrollment import active_account, activity
from .identity import bound, chat_account, chat_bound, connector_namespace, directory, reserve
from . import invitations, invited, libre, mattermost, teams, walkin

router = APIRouter()
Platform = Literal["jabber", "slack", "mattermost", "teams"]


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
    if (not isinstance(cid, str) or not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', cid)
            or not isinstance(text, str) or not text.strip() or len(text) > 101000):
        raise TurnHeld
    if 'event' in item:
        can_create = db.chat_choices.find_one({'_id': item['choice'], 'version': item['version'],
            'created_cid': {'$ne': cid}, 'active': True, 'present': True}, {'_id': 1})
    else:
        can_create = item['first'] and db.dm_channels.find_one({
            '_id': item['channel'], 'cid': cid, 'epoch': item['epoch'], 'awaiting_first': True}, {'_id': 1})
    account, email = active_account(route['uid'])
    if not account or account['owner'] != owner:
        raise ValueError('Inactive owner')
    if can_create:
        defaults = dict(model=cfg.librechat_model, endpoint='LiteLLM', endpointType='custom',
                        promptPrefix=conversation_prompt(account, route['uid']), mcpServers=['workspace'])

    def prepare(session):
        user = chat_account(chat, email, session)
        if not user or str(user['_id']) != owner or not chat_bound(route['uid'], owner):
            raise ValueError('Identity changed')
        selector = {'conversationId': cid, 'user': owner, 'tenantId': user.get('tenantId')}
        matches = list(chat.conversations.find(selector, {'isArchived': 1, 'endpoint': 1,
            'model': 1, 'endpointType': 1, 'promptPrefix': 1}, session=session).limit(2))
        existing = matches[0] if matches else None
        if (len(matches) > 1 or (existing and existing.get('isArchived')) or
                chat.conversations.find_one({'conversationId': cid, '$nor': [selector]},
                                            {'_id': 1}, session=session)):
            raise TurnHeld
        if 'turn_parent' in item:
            # Never resubmit an uncertain native POST, including a legacy bridge job.
            if not existing or not item.get('submitted_at'):
                raise TurnHeld
            parent = item['turn_parent']
            if item['turn_hash'] != digest(owner, email, cid, mid, parent, text):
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
        if (any(not isinstance(value, str) or not value for value in ids)
                or chat.messages.find_one({'messageId': mid}, {'_id': 1}, session=session)):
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
        keys = list(chat.keys.find({'userId': user['_id'], 'tenantId': user.get('tenantId'),
                                   'name': 'LiteLLM'}, {'expiresAt': 1}, session=session).limit(2))
        if len(keys) != 1:
            raise TurnHeld
        expiry = keys[0].get('expiresAt')
        if expiry is not None and (not isinstance(expiry, datetime) or expiry <= now()):
            raise TurnHeld
        return parent, existing

    # Reconciliation of an already submitted turn needs no new bearer.
    if 'turn_parent' not in item:
        # Wait for native key synchronization before committing a chat attempt.
        ready = db.credential_sync.find_one({'_id': route['uid'], 'org': cfg.org_id,
            'status': 'ready', 'confirmed_until': {'$gt': now()}}, {'target': 1})
        if not ready or not ready.get('target') or decrypt(ready['target']) != {
                'owner_id': owner, 'email': email, 'endpoint': 'LiteLLM'}:
            raise TurnPending
        headers = libre.authorization(owner, email)
    with chat.client.start_session() as session:
        prepared = session.with_transaction(prepare, write_concern=WriteConcern('majority'))
    if prepared is None:
        return
    parent, conversation = prepared
    # Recheck the current grant after the network round trip.
    if 'event' in item:
        row = delivery_row(item)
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
                  'turn_hash': digest(owner, email, cid, mid, parent, text)}})
    if not saved.matched_count:
        raise TurnPending
    with httpx.stream('POST', cfg.librechat_internal_url + '/api/agents/chat/LiteLLM',
                      json=body, headers=headers, timeout=120, trust_env=False,
                      follow_redirects=False) as response:
        if 400 <= response.status_code < 500:
            raise TurnHeld
        for _ in response.iter_bytes():
            pass
    raise TurnPending


PLATFORM_NAMES = {'jabber': 'Cisco Jabber', 'slack': 'Slack', 'mattermost': 'Mattermost',
                  'teams': 'Microsoft Teams'}
ConnectorName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def connector_name(row):
    return row.get('name') or PLATFORM_NAMES[row['platform']]


class Rename(Strict):
    name: ConnectorName


class AccountSettings(Strict):
    name: ConnectorName | None = None

    @field_validator('name')
    @classmethod
    def supplied_name(cls, name):
        if name is None:
            raise ValueError('Omit the name to retain the existing display name')
        return name


class Cisco(AccountSettings):
    jid: str = Field(max_length=512)
    host: str = Field(pattern=r'^[a-zA-Z0-9.-]{1,253}$')
    search_jid: str = Field(default='', max_length=253)
    password: SecretStr | None = Field(default=None, max_length=8192)
    muc_domains: list[str] = Field(default_factory=list, max_length=1000)
    allowed_recipients: list[str] = Field(max_length=1000)


class Slack(AccountSettings):
    team_id: str = Field(pattern='^T[A-Z0-9]{1,63}$')
    user_id: str = Field(pattern='^[UW][A-Z0-9]{1,63}$')
    token: SecretStr | None = Field(default=None, max_length=8192)


class Mattermost(AccountSettings):
    base_url: str = Field(min_length=1, max_length=2048)
    token: SecretStr = Field(min_length=1, max_length=8192)


class Teams(AccountSettings):
    region: Literal['emea', 'amer', 'apac'] = 'emea'
    username: str = Field(min_length=1, max_length=254)
    password: SecretStr | None = Field(default=None, min_length=1, max_length=8192)
    allowed_recipients: list[str] = Field(max_length=1000)


MODELS = {'teams': Teams, 'jabber': Cisco, 'slack': Slack, 'mattermost': Mattermost}
PATTERNS = {'teams': teams.MEMBER, 'jabber': r'[a-z0-9._+-]+@[a-z0-9.-]+', 'slack': r'[UW][A-Z0-9]{1,63}',
            'mattermost': r'[a-z0-9]{26}'}


def service_key(platform, config_id):
    if not re.fullmatch('[0-9a-f]{32}', config_id):
        raise HTTPException(404, 'Unknown connector configuration')
    return {'_id': config_id, 'org': cfg.org_id, 'platform': platform}


def delivery_row(item):
    return db.channel_routes.find_one(service_key(item['platform'], item['config_id']))


def scope(platform, settings):
    if platform == 'teams':
        return 'teams', settings['username']
    if platform == 'jabber':
        return settings['host'].lower(), settings['jid'].lower()
    return settings.get('team_id') or settings['base_url'], settings['user_id']


def require_deployed(platform):
    if platform not in cfg.connectors_enabled:
        raise HTTPException(404, 'Connector not deployed')


def jabber_domain(name):
    # Only DNS names. In particular, reject URL syntax, numeric address
    # variants, local aliases and metadata names before publishing credentials.
    labels = name.split('.')
    return (len(name) <= 253 and len(labels) >= 2 and labels[-1].isalpha()
            and all(HOST_LABEL.fullmatch(label) for label in labels)
            and not name.endswith(('.localhost', '.localdomain', '.docker.internal'))
            and name not in ('metadata.google.internal', 'metadata.azure.internal'))


def trusted(platform, settings):
    if platform not in cfg.connectors_enabled:
        return False
    if platform == 'jabber':
        host, jid = scope(platform, settings)
        domain = jid.rsplit('@', 1)[-1]
        if settings.get('search_jid') and not jabber_domain(settings['search_jid']):
            return False
        return bool(jabber_domain(host) and jabber_domain(domain) and re.fullmatch(PATTERNS['jabber'], jid))
    if platform == 'mattermost':
        return mattermost.approved(settings)
    return True


def senders(platform, config_id=None):
    query = {'org': cfg.org_id, 'platform': platform}
    if config_id is not None:
        query.update(service_key(platform, config_id))
    for entry in db.channel_services.find(query):
        settings = decrypt(entry['settings'])
        if trusted(platform, settings):
            yield entry['_id'], settings


@router.get('/settings/connectors')
def connector_catalog(user=Depends(admin)):
    return {'enabled': list(dict.fromkeys(cfg.connectors_enabled))}


@router.post('/settings/mattermost/verify')
def verify_mattermost(data: Mattermost, user=Depends(admin)):
    require_deployed('mattermost')
    return mattermost.verify(data.base_url, data.token)[1]


def public_settings(platform, row):
    saved = decrypt(row['settings'])
    if platform == 'mattermost':
        fields = dict(base_url=mattermost.public_site(saved['base_url']), username=saved['username'])
    else:
        fields = {k: saved[k] for k in MODELS[platform].model_fields
                  if k not in ('password', 'token', 'name') and k in saved}
        if platform == 'jabber':
            fields.setdefault('muc_domains', [])
            fields.setdefault('search_jid', '')
        if platform == 'teams':
            fields.setdefault('region', 'emea')
    return dict(fields, config_id=row['_id'], name=connector_name(row), configured=True)


@router.get('/settings/{platform}')
def read_settings(platform: Platform, user=Depends(admin)):
    require_deployed(platform)
    rows = db.channel_services.find({'org': cfg.org_id, 'platform': platform}).sort('_id', 1)
    return {'configs': [public_settings(platform, row) for row in rows]}


ServiceSettings = Cisco | Slack | Mattermost | Teams


@router.post('/settings/{platform}', status_code=201)
def create(platform: Platform, data: ServiceSettings, user=Depends(admin)):
    config_id = uuid4().hex
    store_settings(platform, config_id, data, create=True)
    return {'config_id': config_id}


@router.put('/settings/{platform}/{config_id}', status_code=204)
def save(platform: Platform, config_id: str, data: ServiceSettings, user=Depends(admin)):
    store_settings(platform, config_id, data, create=False)


@router.patch('/settings/{platform}/{config_id}', status_code=204)
def rename(platform: Platform, config_id: str, data: Rename, user=Depends(admin)):
    require_deployed(platform)
    result = db.channel_services.update_one(service_key(platform, config_id), {'$set': {'name': data.name}})
    if not result.matched_count:
        raise HTTPException(404, 'Unknown connector configuration')


def store_settings(platform, config_id, data, *, create):
    require_deployed(platform)
    if not isinstance(data, MODELS[platform]):
        raise HTTPException(422, 'Wrong service configuration')
    values = data.model_dump(exclude={'token', 'password', 'name'})
    key = service_key(platform, config_id)
    if platform == 'mattermost':
        site, identity = mattermost.verify(data.base_url, data.token)
        values.update(identity, base_url=site, site_verified=True)
    if platform == 'teams':
        values['username'] = teams.address(data.username)
        values['allowed_recipients'] = sorted({teams.address(v) for v in data.allowed_recipients})
        if (values['username'] in values['allowed_recipients']
                or data.password is not None and not data.password.get_secret_value().strip()):
            raise HTTPException(422, 'Invalid Teams credential or recipient')
    if platform == 'jabber':
        values.update(jid=data.jid.lower(), host=data.host.lower(), search_jid=data.search_jid.lower())
        if data.search_jid and not jabber_domain(values['search_jid']):
            raise HTTPException(422, 'Expected an XEP-0055 service domain')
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
    credential = 'password' if platform in ('jabber', 'teams') else 'token'
    secret = getattr(data, credential)

    def persist(session):
        existing = db.channel_services.find_one(key, session=session)
        if not create and not existing:
            raise HTTPException(404, 'Unknown connector configuration')
        if create and existing:
            raise HTTPException(409, 'Configuration already exists')
        old = decrypt(existing['settings']) if existing else None
        effective_instance = instance
        if (platform == 'mattermost' and old and old.get('user_id') == account
                and instance in mattermost.LOCAL_SITES and old.get('base_url') in mattermost.LOCAL_SITES):
            # An alias change during token rotation must not move the routing scope.
            effective_instance = values['base_url'] = old['base_url']
        same = old and scope(platform, old) == (effective_instance, account)
        if not secret and not same:
            raise HTTPException(422, 'Supply a dedicated service credential')
        values[credential] = secret.get_secret_value() if secret else old[credential]
        name = data.name or (connector_name(existing) if existing else PLATFORM_NAMES[platform])
        if existing and old == values:
            if existing.get('name') != name:
                db.channel_services.update_one(key, {'$set': {'name': name}}, session=session)
            return
        invitations.invalidate(platform, key['_id'], session)
        revoke_credential(existing, session)
        if existing and not same:
            clear_state(config_id, session)
        native = mattermost.public_site(effective_instance) if platform == 'mattermost' else effective_instance
        entry = ChannelService(**key, name=name, identity=digest(cfg.org_id, platform, native, account),
                               settings=encrypt(values))
        if create:
            db.channel_services.insert_one(entry, session=session)
        else:
            db.channel_services.replace_one(key, entry, session=session)
        route = db.channel_routes.find_one(key, session=session)
        policy = dict(config_id=config_id, platform=platform, instance=effective_instance, account=account)
        prior = decrypt(route['policy']) if route else {}
        # Room trust changes must not reset unrelated direct conversations.
        prior.pop('muc_domains', None)
        prior.pop('group', None)
        unchanged = prior == policy
        if platform == 'jabber':
            policy['muc_domains'] = values['muc_domains']
            invited.revoke_untrusted(policy, session)
        if unchanged:
            unset = {'private_pairs_since': ''}
            if platform == 'jabber' and old and old.get('search_jid', '') != values['search_jid']:
                # Require new identity evidence after a directory trust change.
                unset.update(identities='', identities_until='')
            db.channel_routes.update_one(key, {'$set': {'revision': uuid4().hex, 'policy': encrypt(policy)},
                                                '$unset': unset}, session=session)
        else:
            db.channel_routes.replace_one(key, ChannelRoute(**key,
                policy=encrypt(policy), revision=uuid4().hex, since=now().isoformat(),
                routes=encrypt({}), cursor_hash=digest(None)), upsert=True, session=session)

    try:
        with mongo.start_session() as session:
            session.with_transaction(persist)
    except DuplicateKeyError:
        raise HTTPException(409, 'This server and service account are already configured') from None


def clear_state(config_id, session):
    selector = {'config_id': config_id}
    db.actions.delete_many({'org_id': cfg.org_id, 'configuration': config_id}, session=session)
    db.identity_bindings.delete_many({**selector, 'org': cfg.org_id}, session=session)
    db.mining.delete_many({**selector, 'org': cfg.org_id, 'platform': 'mattermost'}, session=session)
    rooms = db.invited_rooms.distinct('_id', selector, session=session)
    db.chat_choices.delete_many({'org': cfg.org_id, 'room': {'$in': rooms}}, session=session)
    channels = db.dm_channels.distinct('_id', selector, session=session)
    db.dm_offsets.delete_many({'_id': {'$in': channels}}, session=session)
    conversations = db.channel_inbox.distinct('cid', selector, session=session)
    conversations.extend(db.dm_channels.distinct('cid', selector, session=session))
    db.dm_sequences.delete_many({'_id': {'$in': conversations}}, session=session)
    for collection in (db.channel_inbox, db.dm_channels, db.invited_rooms, db.group_events):
        collection.delete_many(selector, session=session)
    db.onboarding_outbox.delete_many({'org': cfg.org_id, 'service': config_id}, session=session)
    path = 'invitation_delivery.' + config_id
    db.users.update_many({'org_id': cfg.org_id, path: {'$exists': True}}, {'$unset': {path: ''}}, session=session)
    db.channel_routes.delete_one({'_id': config_id, 'org': cfg.org_id}, session=session)


@router.delete('/settings/{platform}/{config_id}', status_code=204)
def remove(platform: Platform, config_id: str, user=Depends(admin)):
    require_deployed(platform)
    key = service_key(platform, config_id)
    def drop(session):
        entry = db.channel_services.find_one_and_delete(key, session=session)
        if not entry:
            raise HTTPException(404, 'Unknown connector configuration')
        revoke_credential(entry, session)
        clear_state(config_id, session)
    with mongo.start_session() as session:
        session.with_transaction(drop)


def mapped(row, addresses):
    if not row.get('identities_until') or row['identities_until'] <= now():
        return {}
    snapshot = decrypt(row['identities'])
    if snapshot.get('binding_version') != 1:
        return {}
    return {peer: item for peer, item in snapshot['peers'].items()
            if addresses.get(item['uid']) == item['email']}


def eligible(policy, session=None, row=None, addresses=None):
    if 'config_id' not in policy or policy['platform'] not in cfg.connectors_enabled:
        return {}
    if row is None:
        row = db.channel_routes.find_one(service_key(policy['platform'], policy['config_id']), session=session)
        if not row or decrypt(row['policy']) != policy:
            return {}
    identities = mapped(row, directory(session) if addresses is None else addresses)
    by_uid = {item['uid']: (peer, item['since']) for peer, item in identities.items()}
    # A direct walk-in establishes no group delivery authority.
    for person in db.people.find({'org': cfg.org_id, 'source': 'walk_in'}, {'_id': 1}, session=session):
        by_uid.pop(person['_id'], None)
    result = {}
    for binding in db.onboarding.find({'org': cfg.org_id,
                                       'verified_until': {'$gt': now()}}, session=session):
        uid = binding['uid']
        if binding['_id'] == uid and uid in by_uid:
            peer, since = by_uid[uid]
            result[peer] = dict(uid=uid, owner=binding['owner'],
                                cid=binding['url'].rsplit('/', 1)[-1], verified=since)
    return result


def refresh(platform, config_id, session, addresses=None):
    key = service_key(platform, config_id)
    row = db.channel_routes.find_one(key, session=session)
    if not row:
        raise HTTPException(403, 'Configuration unavailable')
    policy = decrypt(row['policy'])
    previous = decrypt(row['routes'])
    routes = {}
    for sender, identity in eligible(policy, session, row, addresses).items():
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


def connector_token(platform):
    if platform == 'teams':
        return cfg.teams_config_token
    return cfg.jabber_config_token if platform == 'jabber' else cfg.worker_tokens.get(platform)


def revoke_credential(entry, session):
    if entry and entry.get('credential_id'):
        db.connector_credentials.delete_one({'_id': entry['credential_id']}, session=session)


def connector_credential(platform, entry, settings, session):
    """Publish only the native secret, bound to this configuration and connector."""
    token = connector_token(platform)
    secret = settings.pop('password' if platform in ('jabber', 'teams') else 'token', None)
    if not token or not secret:
        raise HTTPException(403, 'Missing service credential')
    bearer = token.get_secret_value()
    # The encrypted settings change on every admin save. A new connector bearer
    # must also invalidate the previous document, even without an admin save.
    credential_id = hmac.digest(bearer.encode(), b'jarvis-connector-id-v1:' + entry['_id'].encode() + entry['settings'], 'sha256').hex()
    key = {'_id': credential_id}
    if entry.get('credential_id') != credential_id:
        revoke_credential(entry, session)
        db.channel_services.update_one({'_id': entry['_id']}, {'$set': {'credential_id': credential_id}},
                                       session=session)
    elif db.connector_credentials.find_one(key, {'_id': 1}, session=session):
        return credential_id
    document = seal(platform, credential_id, bearer, secret)
    db.connector_credentials.replace_one(key, document, upsert=True, session=session)
    return credential_id


def authenticate(platform: Platform, bearer: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
    require_deployed(platform)
    token = connector_token(platform)
    if not token or not hmac.compare_digest(token.get_secret_value().encode(), bearer.credentials.encode()):
        raise HTTPException(403, 'Untrusted connector')
    return platform


@router.get('/internal/{platform}/configs')
def configs(platform=Depends(authenticate)):
    def read(session):
        result = []
        for entry in db.channel_services.find({'org': cfg.org_id, 'platform': platform},
                                              {'settings': 1}, session=session):
            result.append(dict(config_id=entry['_id'], revision=hashlib.sha256(entry['settings']).hexdigest()))
        return {'configs': sorted(result, key=lambda item: item['config_id'])}
    with mongo.start_session() as session:
        return session.with_transaction(read)


def service(request: Request, platform=Depends(authenticate),
            config_id: str = Header(alias='X-Jarvis-Config-Id')):
    if len(request.headers.getlist('X-Jarvis-Config-Id')) != 1:
        raise HTTPException(400, 'Ambiguous configuration')
    entry = db.channel_services.find_one(service_key(platform, config_id))
    if not entry or not trusted(platform, decrypt(entry['settings'])):
        raise HTTPException(403, 'Configuration unavailable')
    return config_id


class Identity(Strict):
    uid: str
    member_id: str = Field(min_length=1, max_length=512)


class IdentitySnapshot(Strict):
    revision: str
    instance: str
    account: str
    identities: list[Identity]


def configuration(platform, config_id, update=None):
    def read(session):
        key = service_key(platform, config_id)
        entry = db.channel_services.find_one(key, session=session)
        settings = decrypt(entry['settings']) if entry else {}
        if not entry or not trusted(platform, settings):
            raise HTTPException(403, 'Configuration unavailable')
        row = db.channel_routes.find_one(key, session=session)
        if not row:
            raise HTTPException(403, 'Missing service policy')
        policy = decrypt(row['policy'])
        if (policy['config_id'] != config_id or policy['platform'] != platform
                or scope(platform, settings) != (policy['instance'], policy['account'])):
            raise HTTPException(403, 'Service scope changed')
        addresses = directory(session)
        fingerprint = digest('ldap-v1', cfg.org_id, addresses)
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
                        or (platform == 'teams' and addresses[uid] == policy['account'])
                        or not re.fullmatch(PATTERNS[platform], peer)
                        or (platform == 'jabber' and peer.split('@')[-1] in policy.get('muc_domains', []))):
                    raise HTTPException(422, 'Invalid or ambiguous connector identity')
                seen.add(uid)
                old = previous.get(peer)
                if not old or old['uid'] != uid:
                    reserve(uid, connector_namespace(platform, policy['instance'], config_id), peer, session)
                peers[peer] = dict(uid=uid, email=addresses[uid],
                                   since=old['since'] if old and old['uid'] == uid else stamp)
            row['identities_until'] = now() + timedelta(seconds=180)
        if changed or update is not None:
            if changed or peers != stored.get('peers'):
                row['revision'] = uuid4().hex
            row['identities'] = encrypt(dict(binding_version=1, directory=fingerprint, peers=peers))
            row.pop('claim', None)
            db.channel_routes.replace_one(key, row, session=session)
        row, policy, routes = refresh(platform, config_id, session, addresses)
        credential_id = connector_credential(platform, entry, settings, session)
        # Allowlist public settings so future secret fields cannot cross HTTP.
        fields = set(MODELS[platform].model_fields) - {'password', 'token', 'name'}
        if platform == 'mattermost':
            fields.update(('base_url', 'user_id'))
        settings = {k: v for k, v in settings.items() if k in fields}
        settings['credential_id'] = credential_id
        settings['instance'] = policy['instance']
        settings['directory'] = [dict(uid=uid, email=email) for uid, email in sorted(addresses.items())]
        settings['group_channels'] = invited.known(policy, session)
        if platform == 'jabber':
            settings.setdefault('search_jid', '')
            settings['muc_domains'] = policy.get('muc_domains', [])
            settings['rooms'] = settings['group_channels']
        if platform == 'teams':
            settings.setdefault('region', 'emea')
            settings['cursors'] = teams.cursors(invited.service_scope(policy), row['since'], session)
        verified = mapped(row, addresses)
        field = 'invitation_delivery.' + config_id
        attempts = {u['_id']: u['invitation_delivery'][config_id] for u in db.users.find(
            {'org_id': cfg.org_id, field: {'$exists': True}}, {field: 1}, session=session)}
        starts = walkin.lifecycle_starts({match['uid'] for match in verified.values()}, session)
        cutoffs = {peer: walkin.direct_since(row['since'], match, attempts.get(match['uid']),
                                            starts.get(match['uid']))
                   for peer, match in verified.items()}
        return dict(settings, revision=row['revision'], allowed_senders=list(verified),
                    receive_since=row['since'], sender_since=cutoffs,
                    cursor=decrypt(row['cursor']) if row.get('cursor') else None)

    with mongo.start_session() as session:
        return session.with_transaction(read)


@router.get('/internal/{platform}')
def internal(platform: Platform, config_id: str = Depends(service)):
    return configuration(platform, config_id)


@router.post('/internal/{platform}/identities')
def identities(data: IdentitySnapshot, platform: Platform, config_id: str = Depends(service)):
    return configuration(platform, config_id, data)


class Channel(Strict):
    verified_email: str | None = Field(default=None, max_length=320)
    channel_type: Literal['D', 'group'] = 'D'
    instance: str | None = Field(default=None, max_length=2048)
    members: list[str] | None = Field(default=None, max_length=10000)
    name: str = Field(default='', max_length=512)
    revision: str
    sender: str | None = Field(default=None, max_length=512)
    channel_id: str = Field(min_length=1, max_length=512)


class ChannelDiscovery(Channel):
    require_opt_in: bool = False


class Inbound(Channel):
    sender: str = Field(min_length=1, max_length=512)
    occurred_at: str = Field(min_length=1, max_length=64)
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
    return digest(cfg.org_id, policy['config_id'], policy['platform'], policy['instance'], policy['account'], channel)


def lookup(platform, policy, channel, sender, route, session, channel_type='D'):
    if ((platform == 'teams' and not re.fullmatch(teams.CHAT, channel))
            or (platform == 'jabber' and channel != sender)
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
        if target['uid'] != route['uid'] or (target.get('owner') and route.get('owner')
                                              and target['owner'] != route['owner']):
            raise HTTPException(409, 'Channel identity changed')
        if target.get('activation') and 'activation' not in route:
            # An explicit onboarding send cannot replace a pending direct stream.
            return old
        if target['cid'] == route['cid']:
            if 'group' in target:
                target.pop('group')
                db.dm_channels.update_one(key, {'$set': {'target': encrypt(target)}}, session=session)
            return old
    return None


def bind(policy, channel, sender, route, session, onboarding=False, channel_type='D'):
    key = channel_key(policy, channel)
    link = lookup(policy['platform'], policy, channel, sender, route, session, channel_type)
    if link:
        if onboarding and decrypt(link['target']).get('cid') != route['cid']:
            raise HTTPException(409, 'This channel already has a different chat')
        if onboarding and link['epoch'] != route['epoch']:
            raise HTTPException(409, 'Channel eligibility changed')
        if link['epoch'] != route['epoch']:
            db.dm_channels.update_one({'_id': key}, {'$set': {
                'epoch': route['epoch'], 'target': encrypt(route)}}, session=session)
        return link['cid'], link.get('awaiting_first', False)
    # Distinct service accounts must never share the owner's welcome chat.
    cid = str(uuid5(
        NAMESPACE_URL, 'jarvis:channel:' + digest(key, route['epoch'], route['owner'])))
    db.dm_channels.replace_one({'_id': key}, DMChannel(_id=key, config_id=policy['config_id'], sender=digest(sender), epoch=route['epoch'], channel_type=channel_type,
        cid=cid, target=encrypt(route), awaiting_first=True), upsert=True, session=session)
    return cid, True


def premap_onboarding(config_id, recipient):
    def prepare(session):
        row, policy, routes = refresh('jabber', config_id, session)
        route = routes.get(recipient)
        if not route:
            raise HTTPException(403, 'No verified onboarding destination')
        bind(policy, recipient, recipient, route, session, onboarding=True)

    with mongo.start_session() as session:
        session.with_transaction(prepare)


def transact(platform, config_id, data, action):
    def persist(session):
        row, policy, routes = refresh(platform, config_id, session)
        if row['revision'] != data.revision:
            return None  # Commit the refreshed revision before rejecting stale buffered traffic.
        entry = db.channel_services.find_one(service_key(platform, config_id), session=session)
        if not entry or not trusted(platform, decrypt(entry['settings'])):
            raise HTTPException(403, 'Configuration unavailable')
        if data.instance is not None and data.instance != policy['instance']:
            raise HTTPException(403, 'Wrong service instance')
        if platform == 'teams':
            if data.instance != policy['instance'] or not re.fullmatch(teams.CHAT, data.channel_id or ''):
                raise HTTPException(422, 'Invalid Teams chat ID')
            if isinstance(data, Inbound) and not re.fullmatch(teams.MESSAGE, data.message_id):
                raise HTTPException(422, 'Invalid Teams message ID')
            if isinstance(data, Cursor) and (not re.fullmatch(teams.MESSAGE, data.cursor)
                    or data.previous is not None and (not re.fullmatch(teams.MESSAGE, data.previous)
                                                     or int(data.cursor) <= int(data.previous))):
                raise HTTPException(422, 'Invalid Teams cursor')
        if data.channel_type == 'group':
            if getattr(data, 'verified_email', None) is not None or data.instance != policy['instance'] or not data.channel_id:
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


def direct_sender(data, row, policy, routes, session):
    platform = policy['platform']
    peers = mapped(row, directory(session))
    uid, email = walkin.sender(data, policy, peers, PATTERNS[platform])
    link = lookup(platform, policy, data.channel_id, data.sender, None, session)
    route = routes.get(data.sender)
    user = db.users.find_one({'_id': uid, 'org_id': cfg.org_id},
                             {'invitation_delivery': 1}, session=session) or {}
    attempt = user.get('invitation_delivery', {}).get(policy['config_id'])
    start = walkin.lifecycle_starts([uid], session).get(uid)
    since = walkin.direct_since(row['since'], peers.get(data.sender), attempt, start)
    if link:
        target = decrypt(link['target'])
        if target['uid'] != uid or (route and target.get('owner') and target['owner'] != route['owner']):
            raise HTTPException(409, 'Channel identity changed')
        if target.get('activation') == row['since']:
            # Keep the original stream and cursor as provisioning and snapshots advance.
            if route and not target.get('owner'):
                target.update(owner=route['owner'], cid=route['cid'])
            if start is not None:
                target['since'] = max(datetime.fromisoformat(target['since']), start).isoformat()
            return email, target, link
        if not route and target.get('owner'):
            route = dict(target, epoch=uuid4().hex)
    if not route:
        route = dict(uid=uid, owner=None, cid=None, epoch=uuid4().hex)
    return email, dict(route, activation=row['since'], since=since), link


@router.post('/internal/{platform}/channels')
def channels(data: ChannelDiscovery, platform: Platform, config_id: str = Depends(service)):
    def persist(session, row, policy, routes):
        if data.channel_type == 'group':
            return invited.discover(data, row, policy, routes, channel_key(policy, data.channel_id), session)
        if 'require_opt_in' in data.model_fields_set:
            raise HTTPException(422, 'require_opt_in applies only to group discovery')
        _, route, link = direct_sender(data, row, policy, routes, session)
        offset = db.dm_offsets.find_one({'_id': link['_id'], 'epoch': route['epoch']},
                                        session=session) if link else None
        since = route['since']
        return dict(since=since, cursor=decrypt(offset['cursor']) if offset else None)
    return transact(platform, config_id, data, persist)


@router.post('/internal/{platform}/cursor', status_code=204)
def cursor(data: Cursor, platform: Platform, config_id: str = Depends(service)):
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
            if not link or (decrypt(link['target']).get('activation') != row['since']
                            and link['epoch'] not in {v['epoch'] for v in routes.values()}):
                raise HTTPException(409, 'Channel not mapped')
            selector = {'_id': key, 'epoch': link['epoch']}
            if data.previous is None:
                old = collection.find_one({'_id': key}, session=session)
                if not old or old['epoch'] != link['epoch']:
                    offset = dict(selector, cursor=encrypt(data.cursor), cursor_hash=digest(data.cursor))
                    if platform == 'teams':
                        offset.update(scope=invited.service_scope(policy), activation=row['since'],
                                      channel=encrypt(data.channel_id))
                    collection.replace_one({'_id': key}, offset, upsert=True, session=session)
                    return True
        selector['cursor_hash'] = digest(data.previous)
        result = collection.update_one(selector, {'$set': {
            'cursor': encrypt(data.cursor), 'cursor_hash': digest(data.cursor)}}, session=session)
        if not result.matched_count:
            raise HTTPException(409, 'Refresh archive cursor')
        return True
    transact(platform, config_id, data, advance)


@router.post('/internal/{platform}/inbound')
def inbound(data: Inbound, platform: Platform, config_id: str = Depends(service)):
    if not data.text.strip():
        raise HTTPException(422, 'Empty message')

    def accept(session, row, policy, routes):
        channel = channel_key(policy, data.channel_id)
        if data.channel_type == 'group':
            sender = mapped(row, directory(session)).get(data.sender)
            if not sender or not db.people.find_one({'_id': sender['uid'], 'org': cfg.org_id, 'source': 'gs'},
                                                     {'_id': 1}, session=session):
                raise HTTPException(403, 'Unverified group sender')
            result = invited.accept(data, row, policy, routes, channel, session)
            if result['status'] == 'accepted':
                activity(sender['uid'], session, datetime.fromisoformat(data.occurred_at))
            return result
        email, route, link = direct_sender(data, row, policy, routes, session)
        key = digest(channel, data.message_id)
        if db.channel_inbox.find_one({'_id': key}, {'_id': 1}, session=session):
            return {'status': 'duplicate'}
        occurred = walkin.check_time(data.occurred_at, route['since'])
        reply = walkin.receive(route['uid'], email, policy, data, session, occurred)
        if link and link['epoch'] == route['epoch']:
            cid, first = link['cid'], link.get('awaiting_first', False)
            db.dm_channels.update_one({'_id': channel}, {'$set': {'target': encrypt(route)}}, session=session)
        else:
            cid, first = bind(policy, data.channel_id, data.sender, route, session)
        sequence = db.dm_sequences.find_one_and_update({'_id': cid}, {'$inc': {'seq': 1}},
            upsert=True, return_document=ReturnDocument.AFTER, session=session)
        receipt = ChannelInbox(_id=key, org=cfg.org_id, platform=platform, config_id=config_id,
            channel=channel, epoch=route['epoch'], cid=cid, first=first, sequence=sequence['seq'],
            created=now(), due=now(), pending=not reply)
        if not reply:
            receipt['payload'] = encrypt(dict(text=data.text, sender=data.sender, thread=data.thread,
                                              message_id=data.message_id))
        # Commit the deduplication receipt before releasing a one-time reply to the receiving connector.
        db.channel_inbox.insert_one(receipt, session=session)
        if reply:
            return {'status': 'accepted', 'walk_in_error': reply}
        return {'status': 'accepted'}
    return transact(platform, config_id, data, accept)


def delivery_target(item, sender):
    row = delivery_row(item)
    if not row:
        return None
    if item.get('private_since'):
        return None
    policy = decrypt(row['policy'])
    link = db.dm_channels.find_one({'_id': item['channel'], 'epoch': item['epoch'],
                                    'cid': item['cid'], 'sender': digest(sender)})
    if not link:
        return None
    target = decrypt(link['target'])
    if 'activation' in target:
        if target['activation'] != row['since']:
            return None
        uid = target['uid']
        if not bound(uid, connector_namespace(item['platform'], policy['instance'], item['config_id']), sender):
            return None
        account, email = active_account(uid)
        if not account:
            raise TurnPending
        match = mapped(row, {uid: email}).get(sender)
        if not match:
            raise TurnPending
        if target.get('owner') and target['owner'] != account['owner']:
            return None
        return dict(uid=uid, owner=account['owner'], cid=account['url'].rsplit('/', 1)[-1],
                    verified=match['since'], epoch=item['epoch'], since=target['since'])
    route = decrypt(row['routes']).get(sender)
    if not route or route['epoch'] != item['epoch'] or target != route:
        return None
    current = eligible(policy).get(sender)
    if not current or any(current[k] != route[k] for k in ('uid', 'owner', 'cid')):
        return None
    return route


def deliver(chat):
    # A blocked conversation must not hold up other channels.
    pending = {'org': cfg.org_id, 'config_id': {'$exists': True}, 'pending': True, 'platform': {'$in': cfg.connectors_enabled}}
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
                row = delivery_row(item)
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


def outbound_routes(platform, config_id, session, revision=None):
    entry = db.channel_services.find_one(service_key(platform, config_id), session=session)
    settings = decrypt(entry['settings']) if entry else {}
    if not entry or not trusted(platform, settings):
        raise HTTPException(403, 'Configuration unavailable')
    row, policy, routes = refresh(platform, config_id, session)
    if revision is not None and row['revision'] != revision:
        raise HTTPException(409, 'Refresh service configuration')
    return row, policy, routes


@router.post('/settings/{platform}/{config_id}/onboard', status_code=202)
def onboard(platform: Platform, config_id: str, data: OnboardingMessage, user=Depends(admin)):
    require_deployed(platform)
    if not data.text.strip():
        raise HTTPException(422, 'Empty onboarding message')
    if platform in ('jabber', 'teams'):
        from .sender import submit
        message = dict(recipient=data.recipient, text=data.text)
        if platform == 'jabber':
            message['thread'] = 'onboarding'
        submit(platform, message, config_id)
        return {'status': 'accepted'}

    def queue(session):
        row, policy, routes = outbound_routes(platform, config_id, session)
        route = routes.get(data.recipient)
        if not route or platform not in cfg.worker_tokens:
            raise HTTPException(403, 'No verified onboarding recipient')
        db.onboarding_outbox.insert_one(Invitation(
            _id=uuid4().hex, service=config_id, revision=row['revision'],
            org=cfg.org_id, uid=route['uid'],
            created=now(), state='queued',
            recipient=encrypt(data.recipient), body=encrypt(data.text), epoch=route['epoch']),
            session=session)

    with mongo.start_session() as session:
        session.with_transaction(queue)
    return {'status': 'accepted'}


@router.get('/internal/{platform}/outbound')
def claim_outbound(revision: str, platform: Platform, config_id: str = Depends(service)):
    if platform in ('jabber', 'teams'):
        raise HTTPException(404, 'Use the dedicated MCP sender')

    def claim(session):
        row, _, routes = outbound_routes(platform, config_id, session, revision)
        job = db.onboarding_outbox.find_one_and_update(
            {'service': config_id,
             '$or': [{'revision': revision}, {'org': cfg.org_id,
                                              'configuration': {'$exists': True}}],
             'state': 'queued'},
            {'$set': {'state': 'claimed', 'revision': revision}, '$unset': {'body': ''}},
            sort=[('created', 1)], session=session)
        if not job:
            return None
        if 'configuration' in job:
            payload = invitations.invitation_payload(job) if invitations.valid(job, platform, session) else None
            if not payload:
                invitations.finish(job, platform, 'failure', session)
                return None
            return dict(payload, id=job['_id'])
        recipient = decrypt(job['recipient'])
        if routes.get(recipient, {}).get('epoch') != job['epoch']:
            return None
        return dict(id=job['_id'], recipient=recipient, text=decrypt(job['body']))

    with mongo.start_session() as session:
        return session.with_transaction(claim) or Response(status_code=204)


@router.post('/internal/{platform}/outbound/{job_id}', status_code=204)
def grant_outbound(job_id: str, data: Grant, platform: Platform, config_id: str = Depends(service)):
    if platform in ('jabber', 'teams'):
        raise HTTPException(404, 'Use the dedicated MCP sender')

    def grant(session):
        selector = {'_id': job_id, 'org': cfg.org_id, 'service': config_id,
                    'revision': data.revision, 'state': 'claimed'}
        job = db.onboarding_outbox.find_one(selector, session=session)
        if not job:
            raise HTTPException(409, 'Unknown or consumed send grant')
        try:
            row, policy, routes = outbound_routes(platform, config_id, session, data.revision)
            if 'configuration' in job and not invitations.prepare(job, platform, row, policy, routes, data, session):
                raise HTTPException(403, 'Recipient no longer eligible')
        except HTTPException as error:
            if 'configuration' not in job:
                raise
            invitations.finish(job, platform, 'failure', session)
            return error
        if 'configuration' in job:
            db.onboarding_outbox.update_one(selector, {'$set': {'state': 'granted'},
                                                       '$unset': {'email': ''}}, session=session)
            return
        peer = decrypt(job['recipient'])
        route = routes.get(peer)
        if data.recipient not in (None, peer) or not route or route['epoch'] != job['epoch']:
            raise HTTPException(403, 'Recipient no longer eligible')
        bind(policy, data.channel_id, peer, route, session, onboarding=True)
        db.onboarding_outbox.delete_one(selector, session=session)

    with mongo.start_session() as session:
        error = session.with_transaction(grant)
        if error:
            raise error


class DeliveryResult(Strict):
    revision: str
    status: Literal['success', 'failure']


@router.post('/internal/{platform}/outbound/{job_id}/result', status_code=204)
def delivery_result(job_id: str, data: DeliveryResult, platform: Platform, config_id: str = Depends(service)):
    def record(session):
        states = ['granted'] if data.status == 'success' else ['claimed', 'granted']
        job = db.onboarding_outbox.find_one({
            '_id': job_id, 'service': config_id, 'org': cfg.org_id,
            'revision': data.revision, 'configuration': {'$exists': True},
            'state': {'$in': states}}, session=session)
        if not job or platform in ('jabber', 'teams'):
            raise HTTPException(409, 'Unknown or ineligible invitation')
        invitations.finish(job, platform, data.status, session)

    with mongo.start_session() as session:
        session.with_transaction(record)
