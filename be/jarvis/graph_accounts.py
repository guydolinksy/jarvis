"""Admin app registrations and independently consented delegated mailboxes."""
from datetime import timedelta
import secrets
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .adapters import graph
from . import intervals
from .auth import admin, current
from .core import cfg, db, decrypt, digest, encrypt, mongo, now
from .enrollment import active_account
from .mail import mailbox

router = APIRouter()
SITES = {'org': cfg.org_id, 'platform': 'graph'}
CALLBACK = cfg.public_url.rstrip('/') + '/api/v1/graph/callback'


class Site(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    sync_interval_seconds: int = Field(ge=1, le=86400)
    tenant: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$')
    client_id: str = Field(pattern=r'^[a-zA-Z0-9-]{1,128}$')
    client_secret: SecretStr | None = Field(default=None, min_length=1, max_length=8192)


class Permission(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    allow_send: bool = False


def site(key, session=None):
    intervals.config_id('graph', key, 422)
    entry = db.channel_services.find_one({**SITES, '_id': key}, session=session)
    if entry:
        intervals.settings('graph', entry)
    return entry


def selector(key, uid=None):
    intervals.config_id('graph', key)
    return dict(org=cfg.org_id, config_id=key, service=uid is None,
                **({'uid': uid} if uid is not None else {}))


def status(row, entry):
    if not row:
        return 'idle'
    if row.get('blocked'):
        return 'reconnect'
    if row.get('lease') and row['due'] > now():
        return 'running'
    if row.get('next_sync_from'):
        seconds = intervals.settings('graph', entry)['sync_interval_seconds']
        if row['next_sync_from'] + timedelta(seconds=seconds) > now():
            return 'idle'
    return 'queued'


def personal_sites(uid):
    account, email = active_account(uid)
    for entry in db.channel_services.find(SITES, {'name': 1, 'sync_interval_seconds': 1, 'poll_interval_seconds': 1}):
        intervals.settings('graph', entry)
        key = entry['_id']
        row = db.scrapers.find_one(selector(key, uid))
        if not row and not (account and email):
            continue
        available = bool(account and email and (not row or decrypt(row['mailbox']) == email))
        yield dict(platform='graph', config_id=key, name=entry['name'], configured=bool(row),
                   continuous=bool(row), status=status(row, entry) if available else 'reconnect',
                   config=dict(config_id=key, allow_send=bool(row and row['allow_send'])))


@router.get('/settings/graph')
def listing(user=Depends(admin)):
    configs = []
    for entry in db.channel_services.find(SITES):
        app = decrypt(entry['settings'])
        grant = db.scrapers.find_one(selector(entry['_id']))
        configs.append(dict(config_id=entry['_id'], name=entry['name'], **intervals.settings('graph', entry),
                            tenant=app['tenant'],
                            client_id=app['client_id'], configured=bool(grant), status=status(grant, entry),
                            mailbox=decrypt(grant['mailbox']) if grant else None,
                            ready=bool(grant and grant.get('ready'))))
    return dict(configs=configs, redirect_uri=CALLBACK)


def clear(key, session):
    from .channels import clear_state
    query = {'org': cfg.org_id, 'config_id': key}
    db.graph_oauth.delete_many(query, session=session)
    db.scrapers.delete_many(query, session=session)
    clear_state(key, session)


def save(data, key=None):
    with mongo.start_session() as session, session.start_transaction():
        old = site(key, session) if key else None
        if key and not old:
            raise HTTPException(404, 'Unknown Graph configuration')
        key = key or uuid4().hex
        prior = decrypt(old['settings']) if old else {}
        tenant, client = data.tenant.lower(), data.client_id.lower()
        if tenant in ('common', 'organizations', 'consumers') or '..' in tenant:
            raise HTTPException(422, 'Specify a single Microsoft tenant ID or domain')
        changed = (tenant, client) != (prior.get('tenant'), prior.get('client_id'))
        if changed and old:
            if db.scrapers.find_one({'org': cfg.org_id, 'config_id': key}, {'_id': 1}, session=session):
                raise HTTPException(409, 'Use a new configuration for a different authorized tenant or client.')
            if not data.client_secret:
                raise HTTPException(422, 'Supply the secret for the new application.')
        secret = data.client_secret.get_secret_value() if data.client_secret else prior.get('client_secret')
        if not secret or not secret.strip() or ('client_secret' in data.model_fields_set and data.client_secret is None):
            raise HTTPException(422, 'Supply the Microsoft client secret')
        settings = dict(tenant=tenant, client_id=client, client_secret=secret)
        entry = dict(**SITES, _id=key, name=data.name, identity=digest(cfg.org_id, 'graph', key),
                     settings=old['settings'] if settings == prior else encrypt(settings),
                     sync_interval_seconds=data.sync_interval_seconds)
        db.channel_services.replace_one({**SITES, '_id': key}, entry, upsert=not old, session=session)
        if old and settings != prior:
            query = {'org': cfg.org_id, 'config_id': key}
            db.graph_oauth.delete_many(query, session=session)
            db.scrapers.update_many(query, {'$set': {'due': now()}, '$unset': {'lease': '', 'blocked': '', 'next_sync_from': ''}},
                                    session=session)
    return {'config_id': key}


@router.post('/settings/graph')
def create(data: Site, user=Depends(admin)):
    return save(data)


@router.put('/settings/graph/{config_id}')
def edit(config_id: str, data: Site, user=Depends(admin)):
    return save(data, config_id)


@router.delete('/settings/graph/{config_id}', status_code=204)
def remove(config_id: str, user=Depends(admin)):
    intervals.config_id('graph', config_id, 422)
    with mongo.start_session() as session, session.start_transaction():
        if not db.channel_services.delete_one({**SITES, '_id': config_id}, session=session).deleted_count:
            raise HTTPException(404, 'Unknown Graph configuration')
        clear(config_id, session)


def owner_email(user, session=None):
    account, email = active_account(user['id'], session)
    if not account or not email or mailbox(user['email']) != email:
        raise HTTPException(403, 'Verified email required')
    return email


def start(request, user, key, service, send):
    entry = site(key)
    if not entry:
        raise HTTPException(404, 'Unknown Graph configuration')
    if not service:
        owner_email(user)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    app = decrypt(entry['settings'])
    db.graph_oauth.insert_one(dict(
        _id=digest(state), org=cfg.org_id, uid=user['id'], config_id=key,
        session=digest(request.cookies['jarvis']), expires=now() + timedelta(minutes=10),
        state=encrypt(dict(service=service, send=send, verifier=verifier, app=digest(app)))))
    return {'url': graph.authorize(app, CALLBACK, state, verifier, send)}


@router.post('/settings/graph/{config_id}/authorize')
def service_consent(config_id: str, request: Request, user=Depends(admin)):
    return start(request, user, config_id, True, True)


@router.post('/platforms/graph/{config_id}/authorize')
def consent(config_id: str, request: Request, data: Permission, user=Depends(current)):
    return start(request, user, config_id, False, data.allow_send)


def modify(key, uid, revoke):
    intervals.config_id('graph', key, 422)
    with mongo.start_session() as session, session.start_transaction():
        db.graph_oauth.delete_many({'org': cfg.org_id, 'config_id': key, 'uid': uid}, session=session)
        query = selector(key, uid)
        if revoke:
            db.scrapers.delete_one(query, session=session)
        elif not db.scrapers.update_one(query, {'$set': {'allow_send': False}}, session=session).matched_count:
            raise HTTPException(404, 'Graph connection unavailable')


@router.put('/platforms/graph/{config_id}', status_code=204)
def disable_send(config_id: str, data: Permission, user=Depends(current)):
    if data.allow_send:
        raise HTTPException(409, 'Authorize Mail.Send through Microsoft')
    modify(config_id, user['id'], False)


@router.delete('/platforms/graph/{config_id}', status_code=204)
def disconnect(config_id: str, user=Depends(current)):
    modify(config_id, user['id'], True)


def profile(client, app, token):
    info = graph.profile(client, token)
    if not info.get('id') or not info.get('mail'):
        raise ValueError('No Microsoft account')
    return digest(app['tenant'], info['id']), mailbox(info['mail'])


def complete(request, user, pending, intent, code):
    key = pending['config_id']
    service = intent['service']
    if service and not user['admin']:
        raise HTTPException(403)
    entry = site(key)
    if not entry or digest(decrypt(entry['settings'])) != intent['app']:
        raise HTTPException(409)
    app = decrypt(entry['settings'])
    with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
        token = graph.token(client, app, intent['send'], grant_type='authorization_code',
                            code=code, code_verifier=intent['verifier'], redirect_uri=CALLBACK)
        account, email = profile(client, app, token['access_token'])
    verified = current(request)
    if not token.get('refresh_token') or verified['id'] != user['id']:
        raise HTTPException(403)
    if service:
        admin(verified)
    with mongo.start_session() as session, session.start_transaction():
        # The callback has one winner. Disconnect, app edits and account deletion cancel pending consent.
        if not db.graph_oauth.delete_one({'_id': pending['_id'], 'expires': {'$gt': now()}},
                                         session=session).deleted_count:
            raise HTTPException(409)
        current_site = site(key, session)
        if not current_site or current_site['settings'] != entry['settings']:
            raise HTTPException(409)
        if not service and owner_email(user, session) != email:
            raise HTTPException(403)
        query = selector(key, None if service else user['id'])
        prior = db.scrapers.find_one(query, session=session)
        if prior and (prior['account'] != account or decrypt(prior['mailbox']) != email):
            raise HTTPException(409)
        source = 'graph:' + digest(cfg.org_id, key, query.get('uid'))
        values = dict(**query, account=account, mailbox=encrypt(email), source_id=source,
                      refresh=encrypt(token['refresh_token']), allow_send=intent['send'], due=now())
        db.scrapers.update_one({'_id': digest(cfg.org_id, source), 'account': account}, {
            '$set': values, '$setOnInsert': {'binding': uuid4().hex, 'ready': False},
            '$unset': {'blocked': '', 'lease': '', 'next_sync_from': ''}}, upsert=True, session=session)


@router.get('/graph/callback')
def callback(request: Request, state: str, code: str = '', user=Depends(current)):
    pending = db.graph_oauth.find_one({'_id': digest(state), 'uid': user['id'], 'org': cfg.org_id,
                                       'session': digest(request.cookies['jarvis']), 'expires': {'$gt': now()}})
    if not pending:
        raise HTTPException(403, 'Graph authorization expired or unavailable')
    intent = decrypt(pending['state'])
    # Claim once before exchanging the code. Keep the row until commit so revocation can cancel it.
    if not intent or not db.graph_oauth.update_one(
            {'_id': pending['_id'], 'state': pending['state'], 'expires': {'$gt': now()}},
            {'$set': {'state': encrypt({})}}).matched_count:
        raise HTTPException(403, 'Graph authorization already used')
    target = '/?graph=' + ('service' if intent['service'] else 'personal')
    try:
        if (not code or 'error' in request.query_params
                or any(len(request.query_params.getlist(k)) != 1 for k in ('code', 'state'))):
            raise ValueError
        complete(request, user, pending, intent, code)
    except Exception:
        db.graph_oauth.delete_one({'_id': pending['_id']})
        return RedirectResponse(target + '&result=error', status_code=303)
    return RedirectResponse(target + '&result=success', status_code=303)


def principal(grant):
    # Jarvis user IDs are hex digests. A service scope can never match a user.
    return 'graph-service:' + grant['config_id'] if grant['service'] else grant['uid']


def permitted(grant):
    if not grant or grant.get('blocked') or not site(grant.get('config_id')):
        return False
    if grant['service']:
        return 'uid' not in grant
    account, email = active_account(grant['uid'])
    return bool(account and email and email == decrypt(grant['mailbox'])
                and db.users.find_one({'org_id': cfg.org_id, '_id': grant['uid'],
                                       'profile': {'$exists': True}}, {'_id': 1}))


def graph_grant(source, binding, **extra):
    return db.scrapers.find_one({'_id': digest(cfg.org_id, source), 'org': cfg.org_id,
                                 'source_id': source, 'binding': binding, **extra})


def sending_sites(session=None):
    return db.scrapers.find({'org': cfg.org_id, 'service': True, 'allow_send': True, 'blocked': {'$exists': False}},
                            {'config_id': 1}, session=session)



def queue_message(entry, uid, email, text, session, authorization=None):
    from .identity import directory_email
    intervals.settings('graph', entry)
    grant = db.scrapers.find_one(selector(entry['_id']), session=session)
    if (not grant or grant.get('blocked') or not grant['allow_send'] or email == decrypt(grant['mailbox'])
            or directory_email(uid, session) != email):
        raise HTTPException(403, 'Graph service or recipient unavailable')
    key = uuid4().hex
    payload = dict(text=text, account=grant['account'], authorization=authorization)
    db.onboarding_outbox.insert_one(dict(
        _id=key, org=cfg.org_id, service=entry['_id'], uid=uid, contact=True,
        state='graph_queued', created=now(), email=encrypt(email), body=encrypt(payload)), session=session)
    return {'status': 'queued', 'id': key}


def admin_message(key, recipient, text):
    from jarvis_common.codec import ldap_uid
    email = mailbox(recipient)
    with mongo.start_session() as session, session.start_transaction():
        entry = site(key, session)
        if not entry:
            raise HTTPException(403, 'Graph service unavailable')
        return queue_message(entry, ldap_uid(cfg.org_id, email), email, text, session)
