"""GS snapshot reconciliation and idempotent LibreChat onboarding."""
import logging
import secrets
from hashlib import sha256
import time
from datetime import timedelta
from threading import Thread
from typing import Literal
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, PyMongoError

from jarvis_common.indexes import onboarding_indexes
from jarvis_common.mongo import Onboarding

from . import libre, walkin
from .auth import admin, current
from .core import cfg, db, decrypt, encrypt, events, mongo, now
from .enrollment import active, choose, cohorts, defaults, enroll
from .credentials import credential_status
from .identity import (canonical, chat_account, chat_bound, chat_email_index, directory, directory_email,
                       owner_address, reserve)
from .invitations import queue
from .channels import PLATFORM_NAMES, connector_name, deliver, conversation_prompt

router = APIRouter()


class WalkInErrorInput(BaseModel, extra='forbid'):
    message: str = Field(max_length=4000)


@router.get('/admin/walk-in-error')
def read_walk_in_error(user=Depends(admin)):
    return {'message': walkin.error_override(), 'default_message': walkin.DEFAULT_WALK_IN_ERROR}


@router.put('/admin/walk-in-error')
def save_walk_in_error(data: WalkInErrorInput, user=Depends(admin)):
    message = data.message if data.message.strip() else ''
    db.walk_in_errors.update_one({'_id': cfg.org_id}, {'$set': {'message': encrypt(message)}}, upsert=True)
    return {'message': message, 'default_message': walkin.DEFAULT_WALK_IN_ERROR}


class CohortInput(BaseModel, extra='forbid'):
    group_ids: list[str | None] = Field(min_length=1)
    system_prompt: str = Field(min_length=1, max_length=16000)
    priority: int = Field(default=100, ge=1, le=1000000)
    platforms: list[Literal['slack', 'mattermost', 'jabber', 'teams', 'telegram', 'email', 'outlook']]
    onboarding_message: str


def cohort_record(cid, data):
    if not data.system_prompt.strip():
        raise HTTPException(422, 'Empty system prompt')
    if any(g is not None and (not g.strip() or g != g.strip() or len(g) > 512) for g in data.group_ids):
        raise HTTPException(422, 'Invalid group ID')
    return dict(_id=cid, org=cfg.org_id, group_ids=list(dict.fromkeys(data.group_ids)),
                priority=data.priority, prompt=encrypt(data.system_prompt),
                platforms=sorted(set(data.platforms)), onboarding_message=encrypt(data.onboarding_message))


def public_cohort(row):
    return dict(id=row['_id'], group_ids=row['group_ids'], priority=row['priority'],
                system_prompt=decrypt(row['prompt']), platforms=row['platforms'],
                onboarding_message=decrypt(row['onboarding_message']))


@router.get('/cohorts')
def list_cohorts(user=Depends(admin)):
    return [public_cohort(row) for row in cohorts()]


@router.post('/cohorts', status_code=201)
def create_cohort(data: CohortInput, user=Depends(admin)):
    row = cohort_record(uuid4().hex, data)
    db.cohorts.insert_one(row)
    return public_cohort(row)


@router.put('/cohorts/{cohort_id}')
def update_cohort(cohort_id: str, data: CohortInput, user=Depends(admin)):
    row = cohort_record(cohort_id, data)
    if not db.cohorts.replace_one({'org': cfg.org_id, '_id': cohort_id}, row).matched_count:
        raise HTTPException(404, 'Unknown cohort')
    return public_cohort(row)


@router.delete('/cohorts/{cohort_id}', status_code=204)
def delete_cohort(cohort_id: str, user=Depends(admin)):
    if not db.cohorts.delete_one({'org': cfg.org_id, '_id': cohort_id}).deleted_count:
        raise HTTPException(404, 'Unknown cohort')


@router.get('/discovery')
def discovery(user=Depends(admin)):
    enrolled = set(db.enrollments.distinct('_id', {'org': cfg.org_id}))
    addresses = directory()
    people = [dict(id=p['_id'], label=decrypt(p['label']))
              for p in db.people.find({'org': cfg.org_id, 'source': 'gs', 'expires': {'$gt': now()}})
              if p['_id'] not in enrolled and p['_id'] in addresses]
    catalog = {'org': cfg.org_id, 'source': 'gs', 'expires': {'$gt': now()}}
    rows = db.discovered_groups.find(catalog, {'group_id': 1, 'name': 1}).sort([('name', 1), ('group_id', 1)])
    return dict(groups=[dict(id=r['group_id'], name=r['name']) for r in rows], people=people)


def invitation_outcomes(deliveries, services):
    outcomes = {}
    for key, delivery in deliveries.items():
        service = services.get(key)
        platform = delivery.get('platform') or (service and service['platform']) or key
        if platform not in PLATFORM_NAMES or delivery.get('status') not in ('initiated', 'success', 'failure'):
            continue
        if service and service['platform'] != platform:
            continue
        if key in PLATFORM_NAMES and key != platform:
            continue
        destination = decrypt(delivery['destination']) if delivery.get('destination') else {}
        outcomes[key] = dict(platform=platform, status=delivery['status'], updated_at=delivery.get('updated_at'),
                             name=connector_name(service) if service else PLATFORM_NAMES[platform],
                             instance=destination.get('instance'), account=destination.get('account'))
    # Platform-only history predates account-scoped attempts. Never assign it to a current account.
    for key, outcome in list(outcomes.items()):
        if key not in PLATFORM_NAMES:
            outcomes.pop(outcome['platform'], None)
    return outcomes


@router.get('/overview/users')
def overview(q: str = '', filter: Literal['total', 'active', 'inactive', 'invited', 'initiated', 'failed', 'no_invitation', 'walk_in'] = 'total',
             offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500), user=Depends(admin)):
    cutoff = now() - timedelta(days=7)
    needle = q.strip().casefold()
    configured = {gid for row in cohorts() for gid in row['group_ids'] if gid is not None}
    counts = dict(total=0, active=0, inactive=0, invited=0, initiated=0, failed=0, no_invitation=0, walk_in=0)
    services = {row['_id']: row for row in db.channel_services.find(
        {'org': cfg.org_id}, {'name': 1, 'platform': 1})}
    connections = {key: dict(config_id=key, platform=service['platform'], name=connector_name(service))
                   for key, service in services.items() if service['platform'] in PLATFORM_NAMES}
    accounts = {u['_id']: u for u in db.users.find(
        {'org_id': cfg.org_id, '$or': [{'invitation_delivery': {'$exists': True}},
                                      {'primary_connection': {'$exists': True}}]},
        {'invitation_delivery': 1, 'primary_connection': 1})}
    rows = []
    for person in db.people.find({'org': cfg.org_id, 'source': {'$in': ['gs', 'walk_in', 'telegram']}}):
        if not canonical(person):
            continue
        name = decrypt(person['label'])
        if needle not in name.casefold():
            continue
        stamp = person.get('last_activity_at')
        account = accounts.get(person['_id'], {})
        outcomes = invitation_outcomes(account.get('invitation_delivery', {}), services)
        statuses = {item['status'] for item in outcomes.values()}
        if stamp:
            bucket = 'active' if stamp >= cutoff else 'inactive'
        elif 'success' in statuses:
            bucket = 'invited'
        elif statuses == {'failure'}:
            bucket = 'failed'
        else:
            bucket = 'initiated' if outcomes else None
        groups = decrypt(person['groups']) if person.get('groups') else []
        walk_in = bool(stamp and configured.isdisjoint(groups))
        counts['total'] += 1
        category = bucket if bucket is not None else 'no_invitation'
        counts[category] += 1
        counts['walk_in'] += int(walk_in)
        if filter in ('total', category) or (filter == 'walk_in' and walk_in):
            rows.append(dict(id=person['_id'], name=name, last_activity_at=stamp,
                             status=bucket, invitation_status=outcomes,
                             primary_connection=connections.get(account.get('primary_connection'))))
            if person['source'] == 'telegram':
                rows[-1]['telegram_id'] = decrypt(person['telegram_peer'])
    rows.sort(key=lambda row: (row['name'].casefold(), row['id']))
    return dict(counts=counts, users=rows[offset:offset + limit], total=len(rows))


class RepeatOnboarding(BaseModel):
    user_ids: list[str] = Field(min_length=1, max_length=500)


def repeat_one(uid, session):
    person = db.people.find_one({'_id': uid, 'org': cfg.org_id}, session=session)
    if not person or person['expires'] <= now() or not canonical(person):
        return 'unavailable', 'Current membership unavailable. Refresh the directory or sign in again.'
    default_enrollment = db.enrollments.find_one({'_id': uid, 'org': cfg.org_id, 'default_walk_in': True},
                                                 {'_id': 1}, session=session)
    winner = choose(person, session, walk_in_reply=bool(default_enrollment))
    if not winner:
        return 'unavailable', 'No matching cohort. Configure a cohort and try again.'
    db.enrollments.update_one({'_id': uid}, {'$setOnInsert': defaults(uid, winner)},
                              upsert=True, session=session)
    db.enrollments.update_one({'_id': uid, 'org': cfg.org_id},
                              {'$unset': {'pending_invitation': ''}}, session=session)
    queued = queue(uid, winner, session)
    if not queued:
        return 'no_recipient', 'No configured service with a verified recipient.'
    # Commit the new attempt and its activity boundary together. A failed
    # queue request leaves the previous activity and cutoff untouched.
    db.people.update_one({'_id': uid, 'org': cfg.org_id},
                         {'$unset': {'last_activity_at': ''}, '$set': {'activity_since': now()}},
                         session=session)
    return 'queued', 'Invitation queued for ' + ', '.join(queued) + '.'


@router.post('/onboarding/again')
def again(data: RepeatOnboarding, user=Depends(admin)):
    results = []
    for uid in dict.fromkeys(data.user_ids):
        try:
            with mongo.start_session() as session:
                status, message = session.with_transaction(lambda tx: repeat_one(uid, tx))
        except PyMongoError:
            status, message = 'unconfirmed', 'Could not confirm queueing. Check before resubmitting.'
        results.append(dict(id=uid, status=status, message=message))
    return dict(results=results)


class Direct(BaseModel):
    uid: str
    cohort_id: str


@router.post('/onboarding/direct', status_code=202)
def direct(data: Direct, user=Depends(admin)):
    def copy_and_invite(session):
        cohort = db.cohorts.find_one({'org': cfg.org_id, '_id': data.cohort_id}, session=session)
        if not cohort or not directory_email(data.uid, session):
            raise HTTPException(404, 'Choose a current directory user and cohort')
        if not enroll(data.uid, cohort, manual=True, session=session):
            raise HTTPException(409, 'Already onboarded or pending')
        queue(data.uid, cohort, session)

    with mongo.start_session() as session:
        session.with_transaction(copy_and_invite)
    return {'status': 'pending'}


@router.get('/onboarding')
def onboarding(user=Depends(current)):
    uid = user['id']
    if not db.enrollments.find_one({'_id': uid, 'org': cfg.org_id}, {'_id': 1}):
        return []
    ready = active(uid)
    state = credential_status(uid)
    # Rebase saved links when the public browser origin changes.
    link = ready['url'] if ready else None
    if link and cfg.librechat_url:
        link = cfg.librechat_url + '/c/' + link.rsplit('/', 1)[-1]
    return [dict(conversation_url=link,
                 status=state['litellm_status'] if ready else 'pending',
                 chat_created=bool(ready), litellm_ready=bool(ready and state['litellm_ready']),
                 litellm_message=state['litellm_message'] if ready else None)]


def provision_mcp(uid, owner, email):
    """Fence concurrent installers by enrollment. Only a confirmed digest becomes usable."""
    scope = {'_id': uid, 'org': cfg.org_id}
    binding = {**scope, 'owner': owner}
    # An explicitly disabled credential stays disabled. Failed installs publish no row.
    if db.mcp_credentials.find_one(scope, {'_id': 1}):
        return
    secret = secrets.token_urlsafe(32)
    digest = sha256(secret.encode('ascii')).hexdigest()
    lease = {**scope, 'mcp_install.digest': digest}

    def reserve_install(session):
        if (owner_address(uid, session) != email or not chat_bound(uid, owner, session)
                or db.mcp_credentials.find_one(scope, {'_id': 1}, session=session)):
            return False
        claimed = db.enrollments.update_one(
            {**scope, '$or': [{'mcp_install': {'$exists': False}}, {'mcp_install.until': {'$lte': now()}}]},
            {'$set': {'mcp_install': {'digest': digest, 'until': now() + timedelta(minutes=2)}}}, session=session)
        return bool(claimed.matched_count)

    def finish_install(session):
        if (owner_address(uid, session) != email or not chat_bound(uid, owner, session)
                or not db.enrollments.update_one(lease, {'$unset': {'mcp_install': ''}}, session=session).matched_count):
            raise ValueError('Owner or credential changed')
        db.mcp_credentials.insert_one({**binding, 'digest': digest, 'active': True}, session=session)

    with mongo.start_session() as session:
        if not session.with_transaction(reserve_install):
            return
        try:
            headers = libre.authorization(owner, email)
            if not db.enrollments.find_one(lease, {'_id': 1}):
                return
            response = httpx.post(cfg.librechat_internal_url + '/api/user/plugins', headers=headers,
                json={'action': 'install', 'pluginKey': 'mcp_jarvis', 'isEntityTool': True,
                      'auth': {'JARVIS_USER_KEY': secret}}, timeout=12, trust_env=False, follow_redirects=False)
            if response.status_code != 200:
                raise RuntimeError('Personal tool setup unavailable')
            session.with_transaction(finish_install)
        except Exception:
            db.enrollments.update_one(lease, {'$unset': {'mcp_install': ''}})
            raise


def provision(chat, defaults, uid, account):
    binding = uid
    owner = str(account['_id'])

    def claim(session):
        if (owner_address(uid, session) != account['email'] or not db.enrollments.find_one(
                {'_id': uid, 'org': cfg.org_id}, {'_id': 1}, session=session)):
            raise ValueError('Directory changed')
        reserve(uid, 'chat-owner', owner, session)

    with mongo.start_session() as session:
        session.with_transaction(claim)
    existing = db.onboarding.find_one({'_id': binding})
    if existing:
        if existing['owner'] != owner or existing['org'] != cfg.org_id or existing['uid'] != uid:
            raise ValueError('Chat identity changed')
        update = {'verified_until': defaults['valid_until']}
        if existing.get('verified_until', now()) <= now():
            update['sync_pending'] = True
        db.onboarding.update_one({'_id': binding, 'owner': owner}, {'$set': update})
        return
    cid = str(uuid5(NAMESPACE_URL, 'jarvis:onboarding:' + binding + ':' + owner))
    mid = str(uuid5(NAMESPACE_URL, 'jarvis:welcome:' + binding + ':' + owner))
    prompt = conversation_prompt(defaults)
    instant = now()
    welcome = ('Welcome! Which messaging platform would you like to connect? '
               'Enter credentials only in the [secure setup form](' + cfg.public_url + '/#connections).')
    if defaults.get('suggestions'):
        names = {'slack': 'Slack', 'mattermost': 'Mattermost', 'jabber': 'Jabber via Alfred', 'teams': 'Teams', 'telegram': 'Telegram',
                 'email': 'Email', 'outlook': 'Outlook via Alfred'}
        welcome += ' Suggested connections: ' + ', '.join(names[k] for k in defaults['suggestions']) + '.'
    scope = {'conversationId': cid, 'user': owner, 'tenantId': account.get('tenantId')}
    if chat.conversations.find_one({'conversationId': cid, '$nor': [scope]}, {'_id': 1}):
        raise ValueError('Conversation scope changed')
    # Seed only an owner-bound chat. Reconciliation never rewrites existing user turns.
    chat.conversations.update_one(scope, {
        '$setOnInsert': {'createdAt': instant, 'updatedAt': instant, 'title': 'Getting started',
                         'endpoint': cfg.librechat_endpoint, 'model': cfg.librechat_model,
                         **({'endpointType': 'custom'} if cfg.librechat_endpoint == 'LiteLLM' else {}),
                         'isArchived': False, 'messages': []},
        '$set': {'promptPrefix': prompt, 'mcpServers': ['jarvis']}
    }, upsert=True)
    message = chat.messages.find_one_and_update({**scope, 'messageId': mid},
        {'$setOnInsert': dict(parentMessageId='00000000-0000-0000-0000-000000000000',
                             sender=cfg.site_name, isCreatedByUser=False, model=cfg.librechat_model,
                             endpoint=cfg.librechat_endpoint, createdAt=instant, updatedAt=instant,
                             text=welcome, content=[{'type': 'text', 'text': welcome}])},
        upsert=True, return_document=True)
    chat.conversations.update_one(scope,
                                   {'$addToSet': {'messages': message['_id']}})
    binding_doc: Onboarding = {
        '_id': binding, 'org': cfg.org_id, 'uid': uid, 'owner': owner,
        'prompt': defaults['prompt'],
        'sync_pending': True,
        'verified_until': defaults['valid_until'], 'url': cfg.librechat_url + '/c/' + cid,
    }

    def save_binding(session):
        enrollment = db.enrollments.update_one({'_id': uid, 'org': cfg.org_id},
                                               {'$unset': {'suggestions': ''}}, session=session)
        if enrollment.matched_count:
            created = db.onboarding.update_one({'_id': binding, 'owner': owner},
                                               {'$setOnInsert': binding_doc}, upsert=True, session=session)
            if created.upserted_id is not None:
                # A first welcome can be waiting for this native owner binding.
                db.enrollments.update_one({'_id': uid, 'org': cfg.org_id, 'skills_due': {'$exists': True}},
                                          {'$set': {'skills_due': now()}}, session=session)

    with mongo.start_session() as session:
        session.with_transaction(save_binding)


def enroll_synced_people():
    """Only configured LDAP membership triggers background enrollment."""
    candidates = cohorts()
    if not candidates:
        return
    enrolled = set(db.enrollments.distinct('_id', {'org': cfg.org_id}))
    for person in db.people.find({'org': cfg.org_id, 'source': 'gs', 'expires': {'$gt': now()}}):
        uid = person['_id']
        if uid in enrolled or not canonical(person):
            continue
        winner = choose(person, candidates=candidates)
        if winner:
            enroll(uid, winner)


def reconcile(chat):
    enroll_synced_people()
    for row in db.enrollments.find({'org': cfg.org_id}):
        uid = row['_id']
        try:
            person = db.people.find_one({'_id': uid, 'org': cfg.org_id, 'source': {'$in': ['gs', 'walk_in', 'telegram']},
                                         'expires': {'$gt': now()}})
            email = owner_address(uid) if person else None
            binding = db.onboarding.find_one({'_id': uid, 'org': cfg.org_id}, {'owner': 1})
            # Bootstrap once. Jibre creates the native account if necessary.
            # Independently confirm its owner before reserving either binding.
            owner = binding['owner'] if binding else None
            if email and not binding:
                owner = libre.issue(email)[0]
            account = chat_account(chat, email) if email else None
            if account and str(account['_id']) == owner:
                valid_until = person['expires']
                if person['source'] in ('walk_in', 'telegram'):
                    valid_until = now() + timedelta(seconds=3 * cfg.onboarding_interval)
                row.update(valid_until=valid_until)
                provision(chat, row, uid, account)
                try:
                    provision_mcp(uid, owner, email)
                except Exception:
                    events.add(1, {'operation': 'mcp_install_deferred'})
                continue
        except Exception:
            events.add(1, {'operation': 'onboarding_deferred'})
        # Retain the binding as evidence even when a match becomes unavailable.
        db.onboarding.update_one({'_id': uid}, {'$set': {'verified_until': now()}})


def delivery_loop(chat):
    while True:
        try:
            deliver(chat)
        except Exception as exc:
            logging.getLogger(__name__).error('Channel queue deferred exception=%s', type(exc).__name__)
            events.add(1, {'operation': 'channel_queue_deferred'})
        time.sleep(2)


def monitor():
    if not all((cfg.librechat_url, cfg.librechat_mongo_url, cfg.librechat_endpoint,
                cfg.librechat_model)):
        raise SystemExit('Incomplete onboarding settings')
    if cfg.jibre_url and not cfg.librechat_internal_url:
        raise SystemExit('Jibre requires JIBRE_URL and LIBRECHAT_INTERNAL_URL')
    chat = MongoClient(cfg.librechat_mongo_url.get_secret_value(),
                       tz_aware=True, serverSelectionTimeoutMS=8000).get_default_database()
    # LibreChat builds its own indexes after MongoDB starts. Keep both
    # provisioning and delivery gated on the same validated lookup.
    delay = 2
    while True:
        try:
            chat_email_index(chat)
            break
        except (RuntimeError, ConnectionFailure):
            print(f'Waiting for LibreChat users email index. Retrying in {delay}s.', flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 60)
    onboarding_indexes(db)
    Thread(target=delivery_loop, args=(chat,), daemon=True, name='channel-delivery').start()
    while True:
        try:
            reconcile(chat)
        except Exception:
            events.add(1, {'operation': 'onboarding_error'})
            print('Onboarding reconciliation deferred', flush=True)
        time.sleep(cfg.onboarding_interval)
