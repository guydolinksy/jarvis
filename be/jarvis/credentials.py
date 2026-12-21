"""API-only reconciliation of owner credentials through native LibreChat routes."""
import json
import re
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pymongo import ReturnDocument

from jarvis_common.codec import normalize_email

from .core import cfg, db, decrypt, digest, encrypt, events, mongo, now
from .enrollment import scope
from .identity import chat_bound, directory_email
from . import libre


class Blocked(Exception):
    """A credential or owner cannot be verified."""


class Superseded(Exception):
    """A newer user change owns the next reconciliation."""


def validate_key(value):
    reserved = [cfg.litellm_master_key, cfg.jibre_token, cfg.jarvis_mcp_token,
                cfg.jabber_mcp_token, cfg.jabber_config_token, cfg.teams_mcp_token, cfg.teams_config_token,
                *cfg.worker_tokens.values()]
    if (not isinstance(value, str) or not 1 <= len(value) <= 4096
            or not value.isascii() or not value.isprintable() or any(c.isspace() for c in value)
            or any(secret and value == secret.get_secret_value() for secret in reserved)):
        raise Blocked
    return value


def schedule(uid, session):
    # Keep an existing lease until the old writer exits. A stale result may
    # never mark a replacement ready or cancel its pending reconciliation.
    db.credential_sync.update_one({'_id': uid, 'org': cfg.org_id}, {
        '$set': {'due': now(), 'request': uuid4().hex, 'status': 'pending', 'attempts': 0}
    }, upsert=True, session=session)


def change_key(uid, value):
    try:
        sealed = encrypt(validate_key(value)) if value is not None else None
    except Blocked:
        raise HTTPException(422, 'Invalid personal LiteLLM credential') from None

    def change(session):
        values = {'litellm_revision': uuid4().hex, 'litellm_revoked': sealed is None}
        update = {'$set': values, '$unset': {'generating': ''}}
        if sealed is None:
            update['$unset']['litellm'] = ''
        else:
            values['litellm'] = sealed
        result = db.users.update_one({'_id': uid, 'org_id': cfg.org_id}, update, session=session)
        if not result.matched_count:
            raise HTTPException(403, 'Unknown owner')
        schedule(uid, session)

    with mongo.start_session() as session:
        session.with_transaction(change)


def identity(uid):
    """Resolve the verified owner independently of cohorts."""
    row = db.onboarding.find_one({**scope(), '_id': uid, 'verified_until': {'$gt': now()}})
    if not row:
        return None
    owner = row['owner']
    email = directory_email(uid)
    if (not email or row['uid'] != uid or not chat_bound(uid, owner)
            or not re.fullmatch('[a-f0-9]{24}', owner)):
        raise Blocked
    if db.onboarding.find_one({'org': cfg.org_id, 'owner': owner, 'uid': {'$ne': uid},
                               'verified_until': {'$gt': now()}}, {'_id': 1}):
        raise Blocked
    return {'owner_id': owner, 'email': email, 'endpoint': 'LiteLLM'}


def credential_status(uid):
    row = db.users.find_one({'_id': uid, 'org_id': cfg.org_id}, {'litellm': 1}) or {}
    job = db.credential_sync.find_one({'_id': uid, 'org': cfg.org_id}) or {}
    state = job.get('status', 'pending')
    if not cfg.jibre_url or not cfg.jibre_token or not cfg.librechat_internal_url:
        state = 'unavailable'
    elif state == 'ready':
        try:
            target = identity(uid)
            if (not target or not job.get('target') or decrypt(job['target']) != target
                    or job['confirmed_until'] <= now()):
                state = 'pending'
        except Blocked:
            state = 'blocked'
    return dict(litellm_key_configured=bool(row.get('litellm')), litellm_status=state,
                litellm_ready=state == 'ready',
                litellm_message=cfg.missing_key_message if state == 'key_required' else None)


def native_key(method, target, check, key=None):
    endpoint = 'LiteLLM'
    path = '/api/keys'
    options = {}
    if method == 'GET':
        options['params'] = {'name': endpoint}
    elif method == 'PUT':
        options['json'] = dict(name=endpoint, expiresAt=None,
                               value=json.dumps({'apiKey': validate_key(key)}, separators=(',', ':')))
    elif method == 'DELETE':
        path += '/' + endpoint
    else:
        raise Blocked
    check()
    try:
        headers = libre.authorization(target['owner_id'], target['email'])
    except libre.Denied:
        raise Blocked from None
    check()
    result = httpx.request(method, cfg.librechat_internal_url + path, headers=headers, **options,
                           timeout=10, trust_env=False, follow_redirects=False)
    if result.status_code in (401, 403, 409, 422):
        raise Blocked
    if method == 'GET' and result.status_code == 200:
        expiry = result.json()['expiresAt']
        if expiry is None:
            return False
        if expiry == 'never':
            return True
        return datetime.fromisoformat(expiry.replace('Z', '+00:00')) > now()
    if (method, result.status_code) in (('PUT', 201), ('DELETE', 204)):
        return
    raise RuntimeError('Native credential request failed')


def litellm_user_id(client, email, check):
    # LiteLLM's email filter is a case-insensitive substring search.
    match = None
    page = 1
    while True:
        check()
        response = client.get('/user/list', params={'user_email': email, 'page': page,
                                                    'page_size': 100, 'sort_by': 'user_id'})
        response.raise_for_status()
        data = response.json()
        users, total = data['users'], data['total']
        if (not isinstance(users, list) or type(total) is not int or data['page'] != page
                or len(users) != min(100, total - (page - 1) * 100)):
            raise Blocked
        for user in users:
            if normalize_email(user['user_email']) != email:
                continue
            match_id = user['user_id']
            if match is not None or not isinstance(match_id, str) or not match_id.strip():
                raise Blocked
            match = match_id
        if page * 100 >= total:
            return match
        page += 1


def ensure_litellm_user(client, email, check):
    user_id = litellm_user_id(client, email, check)
    if user_id is not None:
        return user_id
    check()
    response = client.post('/user/new', json={'user_email': email, 'user_role': 'internal_user',
                                              'auto_create_key': False, 'send_invite_email': False})
    # A concurrent creator may have won. Confirm the unique email binding
    # before generating anything, including after a successful creation.
    if response.status_code not in (400, 409):
        response.raise_for_status()
    user_id = litellm_user_id(client, email, check)
    if not user_id or (response.is_success and response.json()['user_id'] != user_id):
        raise Blocked
    return user_id


def generate(client, owner, email, check):
    # Only a missing credential permits generation. Never fall back to the master
    # for inference or pass it to the adapter. Keep the lease on ambiguous failures.
    user_id = ensure_litellm_user(client, email, check)
    check()
    lease = uuid4().hex
    selector = {**owner, 'litellm': {'$exists': False}, 'litellm_revoked': {'$ne': True},
                'generating': {'$exists': False}}
    if not db.users.update_one(selector, {'$set': {
            'generating': {'id': lease, 'started': now()}}}).matched_count:
        raise Blocked
    try:
        result = client.post('/key/generate', json={'user_id': user_id})
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        db.users.update_one({**owner, 'generating.id': lease}, {'$unset': {'generating': ''}})
        raise
    if result.status_code in (401, 403, 429):
        db.users.update_one({**owner, 'generating.id': lease}, {'$unset': {'generating': ''}})
        raise RuntimeError('Provisioning deferred')
    if result.status_code not in (200, 201):
        raise Blocked
    issued = result.json()
    if issued.get('user_id') != user_id:
        raise Blocked
    key = validate_key(issued['key'])
    revision = uuid4().hex
    if not db.users.update_one({**owner, 'generating.id': lease, 'litellm': {'$exists': False}},
            {'$set': {'litellm': encrypt(key), 'litellm_revision': revision},
             '$unset': {'generating': ''}}).matched_count:
        raise Superseded
    return key, revision


def reconcile(job, selector):
    uid = job['_id']
    owner = {'_id': uid, 'org_id': cfg.org_id}
    user = db.users.find_one(owner, {'litellm': 1, 'litellm_revision': 1, 'litellm_revoked': 1,
                                     'generating': 1}) or {}
    target = identity(uid)
    previous = decrypt(job['target']) if job.get('target') else None
    if previous and not chat_bound(uid, previous['owner_id']):
        raise Blocked
    if (target and previous and job.get('managed')
            and any(previous.get(k) != target[k] for k in ('owner_id', 'email'))):
        raise Blocked
    if previous and previous.get('endpoint') != 'LiteLLM':
        # A legacy receipt proves neither ownership nor readiness of the new key.
        previous = None
        job = dict(job, managed=False, applied=None)
    revoked = user.get('litellm_revoked', False)
    if revoked and job.get('status') == 'revoked' and (not target or target == previous):
        return 'revoked', {}
    if not target and not (previous and (revoked or job.get('managed'))):
        return 'pending', {}
    destination = target or previous
    def check():
        # Only the current job can act. A lost binding may clean up its saved
        # managed key, but cannot provision a new one or target another owner.
        if identity(uid) != target or not db.credential_sync.find_one(
                {**selector, 'until': {'$gt': now()}}, {'_id': 1}):
            raise Superseded

    configured = native_key('GET', destination, check)
    fields = {'target': encrypt(destination)}
    if revoked or not target:
        if configured:
            if not db.credential_sync.find_one(selector, {'_id': 1}):
                raise Superseded
            if not revoked and identity(uid):
                raise Superseded
            native_key('DELETE', destination, check)
            if native_key('GET', destination, check):
                raise RuntimeError('Removal not confirmed')
        return ('revoked' if revoked else 'pending'), dict(fields, managed=False, applied=None)

    revision = user.get('litellm_revision')
    if configured and not revision and not job.get('managed'):
        # A pre-existing LibreChat key has no readable fingerprint. Do not
        # overwrite it with a legacy Jarvis value or mint a second credential.
        return 'ready', dict(fields, managed=False)
    if user.get('litellm'):
        key = validate_key(decrypt(user['litellm']))
        revision = revision or 'legacy'
    elif cfg.litellm_master_key and cfg.litellm_url:
        if 'generating' in user:
            raise Blocked
        check()
        db.users.update_one(owner, {'$setOnInsert': {'org_id': cfg.org_id}}, upsert=True)
        with httpx.Client(base_url=cfg.litellm_url, trust_env=False, follow_redirects=False, timeout=20,
                          headers={'Authorization': 'Bearer ' + cfg.litellm_master_key.get_secret_value()}) as client:
            key, revision = generate(client, owner, target['email'], check)
    else:
        return 'key_required', fields
    if not configured or job.get('applied') != revision or not job.get('managed'):
        if identity(uid) != target:
            raise Superseded
        # Persist intent before the remote write so a lost response, revocation
        # or worker restart can be reconciled against this exact owner.
        if not db.credential_sync.update_one(selector, {'$set': {
                **fields, 'managed': True, 'applied': None}}).matched_count:
            raise Superseded
        native_key('PUT', target, check, key)
        if not native_key('GET', target, check):
            raise RuntimeError('Provisioning not confirmed')
    return 'ready', dict(fields, managed=True, applied=revision)


def discover():
    for binding in db.onboarding.find({**scope(), 'sync_pending': True},
                                      {'uid': 1, 'owner': 1}).limit(100):
        def enqueue(session):
            result = db.onboarding.update_one({**binding, 'sync_pending': True},
                                              {'$unset': {'sync_pending': ''}}, session=session)
            if result.matched_count:
                schedule(binding['uid'], session)
        with mongo.start_session() as session:
            session.with_transaction(enqueue)


def process():
    lease = uuid4().hex
    job = db.credential_sync.find_one_and_update({
        'org': cfg.org_id, 'due': {'$lte': now()},
        '$or': [{'until': {'$exists': False}}, {'until': {'$lte': now()}}]},
        {'$set': {'lease': lease, 'until': now() + timedelta(minutes=3)}},
        sort=[('due', 1)], return_document=ReturnDocument.AFTER)
    if not job:
        return False
    selector = {'_id': job['_id'], 'lease': lease, 'request': job['request']}
    fields = {}
    try:
        try:
            state, fields = reconcile(job, selector)
        except Blocked:
            state = 'blocked'
        except Superseded:
            state = 'pending'
        except Exception:
            state = 'unavailable'
            events.add(1, {'operation': 'jibre_deferred'})
        failed = state in ('blocked', 'unavailable')
        attempts = min(7, job.get('attempts', 0) + 1) if failed else 0
        delay = min(300, 5 * 2 ** attempts) if failed else 60
        fields.update(status=state, attempts=attempts, due=now() + timedelta(seconds=delay),
                      confirmed_until=now() + timedelta(seconds=120))
        db.credential_sync.update_one(selector, {'$set': fields})
    finally:
        db.credential_sync.update_one({'_id': job['_id'], 'lease': lease},
                                      {'$unset': {'lease': '', 'until': ''}})
    return True


def run(stop):
    while not stop.is_set():
        try:
            discover()
            for _ in range(100):
                if stop.is_set() or not process():
                    break
            else:
                continue
        except Exception:
            events.add(1, {'operation': 'jibre_queue_deferred'})
        stop.wait(2)
