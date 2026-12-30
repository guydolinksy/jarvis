"""Encrypted mailbox sites and single-grant SMTP jobs."""
import hashlib
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pymongo.errors import DuplicateKeyError

from jarvis_common.codec import ldap_uid, normalize_email, is_telegram_address
from jarvis_common.mongo import EmailService, Invitation

from .skills.email_delivery.scripts import inbox, outbox
from . import intervals
from .auth import admin
from .core import cfg, db, decrypt, digest, encrypt, mongo, now
from .identity import directory_email

router = APIRouter()
private = APIRouter()
FIELDS = ('imap_host', 'imap_port', 'smtp_host', 'smtp_port', 'username')


def deployed():
    if 'email' not in cfg.connectors_enabled:
        raise HTTPException(404, 'Email not deployed')


def scope():
    return {'org': cfg.org_id, 'platform': 'email'}


def sites(session=None):
    return db.channel_services.find(scope(), session=session)


def mailbox(value):
    email = normalize_email(value)
    if (len(email) > 254 or is_telegram_address(email)
            or not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+", email)):
        raise HTTPException(422, 'Invalid mailbox')
    return email


class Site(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str = Field(min_length=1, max_length=100)
    trusted_authserv_id: str
    poll_interval_seconds: int = Field(ge=1, le=120)
    sync_interval_seconds: int = Field(ge=1, le=86400)
    imap_host: str
    imap_port: int = Field(ge=1, le=65535)
    smtp_host: str
    smtp_port: int = Field(ge=1, le=65535)
    username: str
    password: SecretStr | None = Field(default=None, min_length=1, max_length=8192)

    @field_validator('imap_host', 'smtp_host', 'trusted_authserv_id')
    @classmethod
    def host(cls, value):
        from .channels import jabber_domain
        value = value.strip().lower()
        if not value.isascii() or not jabber_domain(value):
            raise ValueError('Invalid mail host')
        return value


def authserv(settings):
    value = settings.get('trusted_authserv_id')
    try:
        if isinstance(value, str):
            return Site.host(value)
    except ValueError:
        pass
    raise intervals.ContractError('Email requires trusted_authserv_id as a valid receiving server hostname.')


@router.get('/settings/email')
def listing(user=Depends(admin)):
    deployed()
    configs = []
    for entry in sites():
        settings = decrypt(entry['settings'])
        configs.append(dict(config_id=entry['_id'], name=entry['name'], **intervals.settings('email', entry),
                            trusted_authserv_id=authserv(settings), **{k: settings[k] for k in FIELDS}))
    return {'configs': configs}


def save(data, config_id=None):
    deployed()
    name = data.name.strip()
    if not name:
        raise HTTPException(422, 'Name required')
    if config_id is not None:
        intervals.config_id('email', config_id, 422)
    key = {**scope(), '_id': config_id or uuid4().hex}

    def write(session):
        current = db.channel_services.find_one(key, session=session)
        if config_id and not current:
            raise HTTPException(404, 'Unknown email configuration')
        old = decrypt(current['settings']) if current else {}
        values = {k: getattr(data, k) for k in FIELDS}
        values['trusted_authserv_id'] = data.trusted_authserv_id
        values['username'] = mailbox(values['username'])
        identity = digest(cfg.org_id, 'email', values['smtp_host'], values['smtp_port'], values['username'])
        same_inbox = current and all(old[k] == values[k] for k in ('imap_host', 'imap_port', 'username'))
        if data.password is None and (not same_inbox or identity != current['identity']):
            raise HTTPException(422, 'Enter the service password for this mail account')
        values['password'] = data.password.get_secret_value() if data.password is not None else old['password']
        if not values['password'].strip():
            raise HTTPException(422, 'Enter the service password')
        entry = EmailService(**key, name=name, identity=identity, poll_interval_seconds=data.poll_interval_seconds,
                             sync_interval_seconds=data.sync_interval_seconds,
                             settings=current['settings'] if values == old else encrypt(values))
        if same_inbox and 'inbox' in current:
            if values == old:
                entry['inbox'] = current['inbox']
            elif 'checkpoint' in current['inbox']:
                entry['inbox'] = {k: current['inbox'][k] for k in ('checked', 'checkpoint')}
        if current:
            db.channel_services.replace_one(key, entry, session=session)
        else:
            db.channel_services.insert_one(entry, session=session)

    with mongo.start_session() as session:
        try:
            session.with_transaction(write)
        except DuplicateKeyError:
            raise HTTPException(409, 'Email account already configured') from None


@router.post('/settings/email', status_code=204)
def create(data: Site, user=Depends(admin)):
    save(data)


@router.put('/settings/email/{config_id}', status_code=204)
def edit(config_id: str, data: Site, user=Depends(admin)):
    save(data, config_id)


@router.delete('/settings/email/{config_id}', status_code=204)
def remove(config_id: str, user=Depends(admin)):
    from .channels import clear_state
    intervals.config_id('email', config_id, 422)
    deployed()
    with mongo.start_session() as session, session.start_transaction():
        if not db.channel_services.delete_one({**scope(), '_id': config_id}, session=session).deleted_count:
            raise HTTPException(404, 'Unknown email configuration')
        db.mining.delete_many({**scope(), 'config_id': config_id}, session=session)
        clear_state(config_id, session)


def endpoints(uid, config_id, session=None):
    intervals.config_id('email', config_id)
    row = db.channel_services.find_one({**scope(), '_id': config_id}, session=session)
    email = directory_email(uid, session)
    if row and email:
        intervals.settings('email', row)
        settings = decrypt(row['settings'])
        return dict(config_id=config_id, imap_host=settings['imap_host'], imap_port=settings['imap_port'],
                    smtp_host=settings['smtp_host'], smtp_port=settings['smtp_port'], username=mailbox(email))


def current_binding(uid, config, session=None):
    site = endpoints(uid, config.get('config_id'), session)
    return bool(site and all(config.get(field) == value for field, value in site.items()))


def password(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > 8192
            or not value.isascii() or not value.isprintable()):
        raise HTTPException(422, 'A valid mailbox password is required')
    return value


def personal_settings(uid, options, supplied, row):
    if (set(options) - {'config_id', 'allow_send', 'smtp_inherit'}
            or set(supplied) - {'password', 'smtp_password'}
            or type(options.get('allow_send', False)) is not bool
            or type(options.get('smtp_inherit', True)) is not bool):
        raise HTTPException(422, 'Invalid email settings')
    site = endpoints(uid, options.get('config_id'))
    if not site:
        raise HTTPException(422, 'Unknown mailbox')
    config = dict(site, allow_send=options.get('allow_send', False),
                  smtp_inherit=options.get('smtp_inherit', True))
    previous = decrypt(row['config']) if row else {}
    unchanged = all(previous.get(k) == v for k, v in site.items())
    saved = decrypt(row['credentials']) if unchanged else {}
    credentials = {'password': password(supplied.get('password', saved.get('password')))}
    if not config['smtp_inherit']:
        old = saved.get('smtp_password') if previous.get('smtp_inherit') is False else None
        credentials['smtp_password'] = password(supplied.get('smtp_password', old))
    return config, credentials


def connection_id(uid, config_id):
    intervals.config_id('email', config_id, 422)
    return digest(cfg.org_id, uid, 'email', config_id)


def personal_accounts(uid, available):
    saved = {}
    fields = {'config': 1, 'config_id': 1, 'status': 1, 'continuous': 1}
    for row in db.mining.find({**scope(), 'uid': uid}, fields):
        config_id = intervals.config_id('email', row.get('config_id'))
        if row['_id'] != connection_id(uid, config_id) or decrypt(row['config']).get('config_id') != config_id:
            raise intervals.ContractError('Email personal grant does not match its owner or config_id.')
        saved[config_id] = row
    names = {}
    if available or saved:
        for entry in sites():
            intervals.settings('email', entry)
            names[entry['_id']] = entry['name']
    for config_id in sorted(set(saved) | (set(names) if available else set())):
        row = saved.get(config_id)
        config = decrypt(row['config']) if row else {}
        status = row['status'] if row else 'idle'
        if not available or config_id not in names:
            status = 'unavailable'
        elif row and not current_binding(uid, config):
            status = 'reconnect'
        yield dict(platform='email', name=names.get(config_id) or config_id, configured=config_id in saved,
                   status=status, continuous=bool(row and row.get('continuous')),
                   config=dict(config_id=config_id, allow_send=config.get('allow_send') is True,
                               smtp_inherit=config.get('smtp_inherit', True)))


def queue_contact(row, uid, email, text, session, *, authorization=None):
    if not row or directory_email(uid, session) != email or email == decrypt(row['settings'])['username']:
        raise HTTPException(403, 'Expected a verified recipient')
    body = dict(text=text, skills=[])
    if authorization is not None:
        body['mcp'] = authorization
    receipt = uuid4().hex
    db.onboarding_outbox.insert_one(Invitation(
        org=cfg.org_id, _id=receipt, service=row['_id'], uid=uid, contact=True, state='queued',
        configuration=hashlib.sha256(row['settings']).hexdigest(), created=now(), email=encrypt(email),
        body=encrypt(body)), session=session)
    return receipt


def contact(config_id, recipient, text):
    email = mailbox(recipient)
    uid = ldap_uid(cfg.org_id, email)
    with mongo.start_session() as session, session.start_transaction():
        row = db.channel_services.find_one({**scope(), '_id': config_id}, session=session)
        queue_contact(row, uid, email, text, session)
    return {'status': 'queued'}


@private.post('/workers/email/outbound/claim', dependencies=[Depends(deployed)])
def claim():
    job = outbox.claim()
    return job if job else Response(status_code=204)


class Result(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    lease: str
    success: bool


@private.post('/workers/email/outbound/{job_id}/result', status_code=204, dependencies=[Depends(deployed)])
def result(job_id: str, data: Result):
    outbox.result(job_id, data)


def service_recipient(uid, channel, session=None):
    from .enrollment import active_account
    from .sender import can_send
    account, email = active_account(uid, session)
    if not account or not email or mailbox(channel) != channel:
        return False
    return channel == email or (can_send(uid, 'email') and
        directory_email(ldap_uid(cfg.org_id, channel), session) == channel)


@private.post('/workers/email/inbox/claim', dependencies=[Depends(deployed)])
def claim_inbox(data: inbox.Strict):
    return inbox.claim() or Response(status_code=204)


@private.post('/workers/email/inbox/{job_id}/page', status_code=204, dependencies=[Depends(deployed)])
def commit_inbox(job_id: str, data: inbox.Page):
    inbox.page(job_id, data)
