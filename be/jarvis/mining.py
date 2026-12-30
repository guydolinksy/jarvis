"""Owner-scoped import leases, independent per email configuration."""
import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pymongo import ReturnDocument

from . import intervals, mail, mattermost
from .identity import directory_email
from .skills.collection_claim.scripts import jobs
from .skills.collection_commit.scripts.pages import commit_page
from .skills.mattermost_access.scripts import accounts as mattermost_accounts
from .auth import current
from .enrollment import active
from .core import cfg, db, decrypt, digest, encrypt, mongo, now

router = APIRouter()
private = APIRouter()
Platform = Literal['slack', 'mattermost', 'email']


def grants(uid, session=None):
    if not active(uid, session):
        return set()
    # An onboarding suggestion never grants access to a personal import.
    available = {'jabber'}
    if directory_email(uid, session):
        available.add('outlook')
        if ('email' in cfg.connectors_enabled
                and db.channel_services.find_one(mail.scope(), {'_id': 1}, session=session)):
            available.add('email')
    if 'slack' in cfg.connectors_enabled:
        available.add('slack')
    if ('mattermost' in cfg.connectors_enabled
            and any(mattermost.sites(session))):
        available.add('mattermost')
    return available


def authorize(uid, platform, session=None):
    if platform not in grants(uid, session):
        raise HTTPException(403, 'Platform unavailable')


def identity(uid, platform, config_id=None):
    if platform == 'email':
        return mail.connection_id(uid, config_id)
    return digest(cfg.org_id, uid, platform)


class Binding(BaseModel):
    model_config = ConfigDict(extra='forbid')
    config: dict
    credentials: dict[str, str]


def validate(platform, config, credentials, *, uid, stored=False, session=None):
    def require(ok):
        if not ok:
            raise HTTPException(422, 'Invalid platform settings')

    key = 'token'
    require(set(credentials) == {key} and 0 < len(credentials[key]) <= 8192)
    require(credentials[key].isascii() and credentials[key].isprintable())
    channels = config.get('channel_ids')
    require(isinstance(channels, list) and 0 < len(channels) <= 1000)
    if platform == 'mattermost':
        intervals.config_id(platform, config.get('config_id'), 409 if stored else 422)
        site = mattermost.selected_site(config, session)
        fields = {'channel_ids', 'config_id'}
        if stored:
            fields.update(('base_url', 'identity'))
            if 'user_id' in config:
                fields.add('user_id')
        require(site and set(config) == fields)
        if stored:
            require(config['base_url'] == site['base_url'] and config['identity'] == site['identity'])
        require(all(isinstance(c, str) and re.fullmatch('[a-z0-9]{26}', c) for c in channels))
        return dict(config, base_url=site['base_url'], identity=site['identity'])
    selected = intervals.config_id('slack', config.get('config_id'), 409 if stored else 422)
    require(set(config) == {'config_id', 'channel_ids', 'team_id', 'user_id'})
    require(all(isinstance(c, str) and re.fullmatch('[A-Z0-9]{2,64}', c)
                for c in [*channels, config['team_id'], config['user_id']]))
    require(credentials[key].startswith('xoxp-') and config['team_id'].startswith('T')
            and config['user_id'][0] in 'UW' and len(set(channels)) == len(channels)
            and all(c[0] in 'CDG' for c in channels))
    intervals.slack_site(config['team_id'], selected, session)
    return config


def slack_binding(row, config, session=None):
    selected = intervals.config_id('slack', row.get('config_id'))
    if config.get('config_id') != selected:
        raise intervals.ContractError('Slack personal configuration ID does not match the saved grant.')
    if row.get('continuous') is not True:
        raise intervals.ContractError('Slack personal sync requires a continuous grant.')
    intervals.slack_site(config.get('team_id'), selected, session)


def platforms(uid):
    from .graph_accounts import personal_sites
    result = list(personal_sites(uid))
    available = grants(uid)
    # A changed or temporarily unavailable service cannot take away the
    # owner's ability to inspect and revoke an existing connection.
    saved = set(db.mining.distinct('platform', {'org': cfg.org_id, 'uid': uid,
                                              'platform': {'$in': ['email', 'mattermost', 'slack']}}))
    for platform in sorted(available | saved):
        if platform == 'email':
            result.extend(mail.personal_accounts(uid, platform in available))
            continue
        if platform in ('jabber', 'outlook'):
            key = uid if platform == 'jabber' else identity(uid, platform)
            configured = bool(db.alfred.find_one({'_id': key, 'org': cfg.org_id}, {'_id': 1}))
            result.append(dict(platform=platform, configured=configured, config={}, status='idle'))
            continue
        row = db.mining.find_one({'_id': identity(uid, platform)})
        config = decrypt(row['config']) if row else {}
        extra = {'continuous': bool(row)} if platform == 'slack' else {}
        stale = platform not in available
        if platform == 'slack':
            extra['sites'] = [] if stale else list(intervals.slack_sites())
            if row:
                slack_binding(row, config)
        if platform == 'mattermost':
            if row and intervals.config_id(platform, row.get('config_id')) != config.get('config_id'):
                raise intervals.ContractError('Mattermost personal configuration ID does not match the saved grant.')
            extra['sites'] = [] if stale else [
                {k: v for k, v in site.items() if k != 'identity'} for site in mattermost.sites()]
            stale = stale or not mattermost.current_site(config)
            config.pop('identity', None)
            config.pop('base_url', None)
            config.pop('user_id', None)
            extra['continuous'] = bool(row and row.get('continuous'))
        status = row['status'] if row else 'idle'
        if stale and row:
            status = 'reconnect'
        result.append(dict(platform=platform, configured=bool(row), config=config, status=status, **extra))
    return result


@router.get('/platforms')
def list_platforms(user=Depends(current)):
    return platforms(user['id'])


@router.put('/platforms/{platform}', status_code=204)
def configure(platform: Platform, data: Binding, user=Depends(current)):
    uid = user['id']
    authorize(uid, platform)
    if platform == 'email':
        save(uid, platform, data.config, data.credentials)
        return
    config = validate(platform, data.config, data.credentials, uid=uid)
    save(uid, platform, config, data.credentials)


class Login(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    config_id: str
    channel_ids: list[str] = Field(min_length=1, max_length=1000)
    login_id: str = Field(min_length=1, max_length=512)
    password: SecretStr = Field(min_length=1, max_length=8192)
    mfa_token: SecretStr | None = Field(default=None, max_length=512)


@router.post('/platforms/mattermost/token', status_code=204)
def generate(data: Login, user=Depends(current)):
    uid = user['id']
    authorize(uid, 'mattermost')
    intervals.config_id('mattermost', data.config_id, 422)
    site = mattermost.selected_site({'config_id': data.config_id})
    if not site or not all(re.fullmatch('[a-z0-9]{26}', c) for c in data.channel_ids):
        raise HTTPException(422, 'Invalid Mattermost site or channels')
    email = directory_email(uid)
    if not email:
        raise HTTPException(403, 'A verified email is required')
    account, credentials = mattermost_accounts.generate(site['base_url'], email, data)
    config = dict(base_url=site['base_url'], identity=site['identity'], config_id=data.config_id,
                  channel_ids=data.channel_ids, user_id=account)
    try:
        save(uid, 'mattermost', config, credentials)
    except Exception:
        mattermost_accounts.revoke(dict(platform='mattermost', continuous=True, config=encrypt(config),
                               credentials=encrypt(credentials)))
        raise


def save(uid, platform, config, credentials):
    key = identity(uid, platform, config.get('config_id'))
    row = db.mining.find_one({'_id': key, 'uid': uid, 'org': cfg.org_id, 'platform': platform})
    if platform == 'email':
        config, credentials = mail.personal_settings(uid, config, credentials, row)
    values = dict(org=cfg.org_id, uid=uid, platform=platform, config=encrypt(config),
                  credentials=encrypt(credentials), status='idle', job_id=None, lease=None,
                  continuous=platform in ('email', 'slack') or 'pat_id' in credentials)
    if values['continuous']:
        values.update(status='queued', due=now(), job_id=uuid4().hex, attempts=0)
    values['config_id'] = config['config_id']
    if platform == 'email':
        prior = decrypt(row['config']) if row else {}
        reset = any(prior.get(k) != config[k] for k in ('username', 'imap_host', 'imap_port'))
    elif platform == 'slack':
        reset = not row or decrypt(row['config']) != config
    else:
        reset = not row or decrypt(row['config']) != config or decrypt(row['credentials']) != credentials
    if reset:
        values['checkpoint'] = encrypt({})
    selector = {'_id': key}
    if row:
        selector.update(config=row['config'], credentials=row['credentials'])
    with mongo.start_session() as session, session.start_transaction():
        authorize(uid, platform, session)
        if platform == 'slack':
            intervals.slack_site(config['team_id'], config['config_id'], session)
        if (platform == 'mattermost' and not mattermost.current_site(config, session)
                or platform == 'email' and not mail.current_binding(uid, config, session)):
            raise HTTPException(409, 'Connection changed')
        changed = db.mining.update_one(selector, {'$set': values, '$unset': {'next_sync_from': ''},
                                                  '$setOnInsert': {'grant_epoch': uuid4().hex}},
                                       upsert=not row, session=session)
        if row and not changed.matched_count:
            raise HTTPException(409, 'Connection changed')
    mattermost_accounts.revoke(row)


@router.delete('/platforms/{platform}', status_code=204)
def disconnect(platform: Platform, config_id: str | None = None, user=Depends(current)):
    uid = user['id']
    key = identity(uid, platform, config_id)
    grant = {'_id': key, 'org': cfg.org_id, 'uid': uid, 'platform': platform}
    if config_id is not None:
        grant['config_id'] = intervals.config_id(platform, config_id, 422)
    removed = db.mining.find_one_and_delete(grant)
    if config_id is not None and not removed:
        raise HTTPException(404, 'No personal grant for this config_id.')
    mattermost_accounts.revoke(removed)


def enqueue(uid, platform, config_id=None):
    if platform not in ('slack', 'mattermost', 'email'):
        raise HTTPException(403, 'Use Alfred for local Jabber import')
    authorize(uid, platform)
    key = identity(uid, platform, config_id)
    if config_id is not None:
        intervals.config_id(platform, config_id, 422)
    if platform == 'slack':
        saved = db.mining.find_one({'_id': key, 'org': cfg.org_id, 'uid': uid, 'platform': platform})
        if not saved:
            raise HTTPException(409, 'Configure Slack credentials first.')
        slack_binding(saved, decrypt(saved['config']))
        if config_id is not None and config_id != saved['config_id']:
            raise HTTPException(409, 'Slack config_id does not match the saved grant.')
    if platform == 'email':
        saved = db.mining.find_one({'_id': key, 'org': cfg.org_id, 'uid': uid, 'config_id': config_id})
        if not saved or not mail.current_binding(uid, decrypt(saved['config'])):
            raise HTTPException(409, 'Reconnect to the current email site')
    if platform == 'mattermost':
        saved = db.mining.find_one({'_id': key, 'org': cfg.org_id, 'uid': uid, 'platform': platform})
        if saved and config_id is not None and config_id != saved.get('config_id'):
            raise HTTPException(409, 'Mattermost config_id does not match the saved grant.')
        if (not saved or intervals.config_id(platform, saved.get('config_id')) != decrypt(saved['config']).get('config_id')
                or not mattermost.current_site(decrypt(saved['config']))):
            raise HTTPException(409, 'Reconnect to the current Mattermost site')
    job = uuid4().hex
    row = db.mining.find_one_and_update({'_id': key, 'status': {'$nin': ['running', 'queued']}},
        {'$set': {'job_id': job, 'status': 'queued', 'due': now(), 'attempts': 0}, '$unset': {'next_sync_from': ''}},
        return_document=ReturnDocument.AFTER)
    if not row and platform == 'slack':
        row = db.mining.find_one_and_update({'_id': key, 'status': 'queued', 'attempts': 0},
                                            {'$min': {'due': now()}, '$unset': {'next_sync_from': ''}})
    if not row:
        row = db.mining.find_one({'_id': key, 'status': {'$in': ['running', 'queued']}})
    if not row:
        raise HTTPException(409, 'Configure credentials first')
    return {'job_id': row['job_id']}


@router.post('/platforms/{platform}/mine', status_code=202)
def mine(platform: Platform, config_id: str | None = None, user=Depends(current)):
    return enqueue(user['id'], platform, config_id)


def worker(platform: Platform):
    if platform not in cfg.connectors_enabled:
        raise HTTPException(403, 'Connector not deployed')
    return platform


@private.post('/workers/{platform}/claim')
def claim(platform=Depends(worker)):
    job = jobs.claim(platform)
    return job if job else Response(status_code=204)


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


@private.post('/workers/{platform}/{job_id}/heartbeat', status_code=204)
def heartbeat(job_id: str, data: Lease, platform=Depends(worker)):
    jobs.heartbeat(platform, job_id, data)


@private.post('/workers/{platform}/{job_id}/finish', status_code=204)
def finish(job_id: str, data: Finish, platform=Depends(worker)):
    jobs.finish(platform, job_id, data)


@private.post('/workers/{platform}/{job_id}/page', status_code=204)
def page(job_id: str, data: Page, platform=Depends(worker)):
    commit_page(platform, job_id, data)
