"""A single encrypted, leased queue entry per user and platform."""
import hmac
import json
import re
import secrets
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ReturnDocument

from jarvis_common.mongo import Page as PageDocument, Record

from . import mattermost
from .auth import current
from .enrollment import active
from .core import cfg, count, db, decrypt, digest, encrypt, mongo, now

router = APIRouter()
Platform = Literal['slack', 'mattermost']
LEASE = timedelta(seconds=300)


def grants(uid, session=None):
    if not active(uid, session):
        return set()
    # All verified users have identical platform availability. An onboarding
    # suggestion never grants access to data or authorizes a history import.
    available = {'jabber'}  # Alfred imports do not require a Cisco login.
    if 'slack' in cfg.connectors_enabled and cfg.worker_tokens.get('slack'):
        available.add('slack')
    if ('mattermost' in cfg.connectors_enabled and cfg.worker_tokens.get('mattermost')
            and any(mattermost.sites(session))):
        available.add('mattermost')
    return available


def authorize(uid, platform, session=None):
    if platform not in grants(uid, session):
        raise HTTPException(403, 'Platform unavailable')


def identity(uid, platform):
    return digest(cfg.org_id, uid, platform)


class Binding(BaseModel):
    model_config = ConfigDict(extra='forbid')
    config: dict
    credentials: dict[str, str]


def validate(platform, config, credentials, *, stored=False):
    def require(ok):
        if not ok:
            raise HTTPException(422, 'Invalid platform settings')

    key = 'token'
    require(set(credentials) == {key} and 0 < len(credentials[key]) <= 8192)
    require(credentials[key].isascii() and credentials[key].isprintable())
    channels = config.get('channel_ids')
    require(isinstance(channels, list) and 0 < len(channels) <= 1000)
    if platform == 'mattermost':
        site = mattermost.selected_site(config)
        require(site and set(config) == ({'channel_ids', 'config_id', 'base_url', 'identity'} if stored
                                         else {'channel_ids', 'config_id'}))
        if stored:
            require(config['base_url'] == site['base_url'] and config['identity'] == site['identity'])
        require(all(isinstance(c, str) and re.fullmatch('[a-z0-9]{26}', c) for c in channels))
        return dict(config, base_url=site['base_url'], identity=site['identity'])
    require(set(config) == {'channel_ids', 'team_id', 'user_id'})
    require(all(isinstance(c, str) and re.fullmatch('[A-Z0-9]{2,64}', c)
                for c in [*channels, config['team_id'], config['user_id']]))
    require(credentials[key].startswith('xoxp-') and config['team_id'].startswith('T')
            and config['user_id'][0] in 'UW' and len(set(channels)) == len(channels)
            and all(c[0] in 'CDG' for c in channels))
    return config


def platforms(uid):
    result = []
    for platform in sorted(grants(uid)):
        if platform == 'jabber':
            configured = bool(db.alfred.find_one({'_id': uid}, {'_id': 1}))
            result.append(dict(platform=platform, configured=configured, config={}, status='idle'))
            continue
        row = db.mining.find_one({'_id': identity(uid, platform)})
        config = decrypt(row['config']) if row else {}
        extra = {}
        if platform == 'mattermost':
            extra['sites'] = [{k: v for k, v in site.items() if k != 'identity'} for site in mattermost.sites()]
            if not mattermost.current_site(config):
                row, config = None, {}
            config.pop('identity', None)
            config.pop('base_url', None)
        result.append(dict(platform=platform, configured=bool(row), config=config,
                           status=row['status'] if row else 'idle', **extra))
    return result


@router.get('/platforms')
def list_platforms(user=Depends(current)):
    return platforms(user['id'])


@router.put('/platforms/{platform}', status_code=204)
def configure(platform: Platform, data: Binding, user=Depends(current)):
    uid = user['id']
    authorize(uid, platform)
    config = validate(platform, data.config, data.credentials)
    key = identity(uid, platform)
    row = db.mining.find_one({'_id': key})
    values = dict(org=cfg.org_id, uid=uid, platform=platform, config=encrypt(config),
                  credentials=encrypt(data.credentials), status='idle', job_id=None, lease=None)
    if platform == 'mattermost':
        values['config_id'] = config['config_id']
    if not row or decrypt(row['config']) != config or decrypt(row['credentials']) != data.credentials:
        values['checkpoint'] = encrypt({})
    selector = {'_id': key}
    if row:
        selector.update(config=row['config'], credentials=row['credentials'])
    changed = db.mining.update_one(selector, {'$set': values}, upsert=not row)
    if row and not changed.matched_count:
        raise HTTPException(409, 'Connection changed')


@router.delete('/platforms/{platform}', status_code=204)
def disconnect(platform: Platform, user=Depends(current)):
    db.mining.delete_one({'_id': identity(user['id'], platform)})


def enqueue(uid, platform):
    if platform not in ('slack', 'mattermost'):
        raise HTTPException(403, 'Use Alfred for local Jabber import')
    authorize(uid, platform)
    key = identity(uid, platform)
    if platform == 'mattermost':
        saved = db.mining.find_one({'_id': key}, {'config': 1})
        if not saved or not mattermost.current_site(decrypt(saved['config'])):
            raise HTTPException(409, 'Reconnect to the current Mattermost site')
    job = uuid4().hex
    row = db.mining.find_one_and_update({'_id': key, 'status': {'$nin': ['running', 'queued']}},
        {'$set': {'job_id': job, 'status': 'queued', 'due': now(), 'attempts': 0}},
        return_document=ReturnDocument.AFTER)
    if not row:
        row = db.mining.find_one({'_id': key, 'status': {'$in': ['running', 'queued']}})
    if not row:
        raise HTTPException(409, 'Configure credentials first')
    return {'job_id': row['job_id']}


@router.post('/platforms/{platform}/mine', status_code=202)
def mine(platform: Platform, user=Depends(current)):
    return enqueue(user['id'], platform)


def worker(platform: Platform, auth: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
    if platform not in cfg.connectors_enabled:
        raise HTTPException(403, 'Connector not deployed')
    secret = cfg.worker_tokens.get(platform)
    if not secret or len(secret.get_secret_value()) < 24 or not hmac.compare_digest(
            secret.get_secret_value().encode(), auth.credentials.encode()):
        raise HTTPException(403, 'Invalid worker identity')
    return platform


@router.post('/workers/{platform}/claim')
def claim(platform=Depends(worker)):
    lease = secrets.token_urlsafe(32)
    row = db.mining.find_one_and_update(
        {'org': cfg.org_id, 'platform': platform, 'status': {'$in': ['queued', 'running']},
         'due': {'$lte': now()}}, {'$set': {'lease': digest(lease), 'due': now() + LEASE,
                                            'status': 'running'}, '$inc': {'attempts': 1}},
        sort=[('due', 1)], return_document=ReturnDocument.AFTER)
    if not row:
        return Response(status_code=204)
    try:
        authorize(row['uid'], platform)
        credentials = decrypt(row['credentials'])
        config = validate(platform, decrypt(row['config']), credentials, stored=True)
    except HTTPException:
        db.mining.update_one({'_id': row['_id'], 'lease': digest(lease)},
                             {'$set': {'status': 'failed', 'lease': None}})
        return Response(status_code=204)
    if platform == 'mattermost':
        config.pop('identity')
        config.pop('config_id')
    return dict(job_id=row['job_id'], user_id=row['uid'], lease=lease, config=config,
                credentials=credentials, checkpoint=decrypt(row['checkpoint']))


class Lease(BaseModel):
    model_config = ConfigDict(extra='forbid')
    lease: str


class Finish(Lease):
    success: bool
    retryable: bool = False


class Item(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_id: str = Field(min_length=1, max_length=1024)
    content: str | None = Field(default=None, max_length=500000)
    provenance: dict
    operation: Literal['upsert', 'delete']


class Page(Lease):
    records: list[Item] = Field(max_length=100)
    checkpoint: dict
    page_id: str = Field(min_length=1, max_length=512)


def locked(platform, job, lease, session=None):
    query = {'org': cfg.org_id, 'platform': platform, 'job_id': job,
             'status': 'running', 'lease': digest(lease), 'due': {'$gt': now()}}
    row = db.mining.find_one(query, session=session)
    if not row or platform not in grants(row['uid'], session):
        raise HTTPException(409, 'Lease lost')
    if platform == 'mattermost' and not mattermost.current_site(decrypt(row['config']), session):
        raise HTTPException(409, 'Mattermost site changed')
    return query, row


def update(query, values, session=None):
    if not db.mining.update_one(query, {'$set': values}, session=session).matched_count:
        raise HTTPException(409, 'Lease lost')


@router.post('/workers/{platform}/{job_id}/heartbeat', status_code=204)
def heartbeat(job_id: str, data: Lease, platform=Depends(worker)):
    query, _ = locked(platform, job_id, data.lease)
    update(query, {'due': now() + LEASE})


@router.post('/workers/{platform}/{job_id}/finish', status_code=204)
def finish(job_id: str, data: Finish, platform=Depends(worker)):
    query, row = locked(platform, job_id, data.lease)
    retry = not data.success and data.retryable and row['attempts'] < 10
    update(query, dict(status='complete' if data.success else 'queued' if retry else 'failed',
                       due=now() + timedelta(seconds=min(900, 2 ** min(row['attempts'], 10))), lease=None))


@router.post('/workers/{platform}/{job_id}/page', status_code=204)
def page(job_id: str, data: Page, platform=Depends(worker)):
    if len(json.dumps(data.checkpoint)) > 500000:
        raise HTTPException(422, 'Checkpoint too large')
    fingerprint = digest(data.model_dump(exclude={'lease'}))

    def commit(session):
        query, row = locked(platform, job_id, data.lease, session)
        pid = digest(row['_id'], job_id, data.page_id)
        previous = db.pages.find_one({'_id': pid}, session=session)
        if previous:
            if previous['hash'] != fingerprint:
                raise HTTPException(409, 'Conflicting page')
            return
        source = 'mining:' + platform + ':' + row['uid']
        for item in data.records:
            if (item.operation == 'upsert') != (item.content is not None):
                raise HTTPException(422, 'Invalid operation')
            key = digest(cfg.org_id, source, row['config_id'], item.record_id) if platform == 'mattermost' else digest(
                cfg.org_id, source, item.record_id)
            old = db.records.find_one({'_id': key}, {'version': 1}, session=session)
            version = old['version'] + 1 if old else 1
            users = [row['uid']] if item.operation == 'upsert' else []
            body = dict(item.model_dump(), source_id=source, source_version=version,
                        access={'resolved': True, 'users': users})
            db.records.replace_one({'_id': key}, Record(_id=key, version=version, org=cfg.org_id,
                users=users, body=encrypt(body), pending=True, due=now()), upsert=True, session=session)
            count('accepted', session)
        db.pages.insert_one(PageDocument(_id=pid, uid=row['uid'], hash=fingerprint), session=session)
        update(query, {'checkpoint': encrypt(data.checkpoint), 'due': now() + LEASE}, session)

    with mongo.start_session() as session:
        session.with_transaction(commit)
