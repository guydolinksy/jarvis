"""GS snapshot reconciliation and idempotent LibreChat onboarding."""
import time
from datetime import timedelta
from threading import Thread
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from jarvis_common.indexes import onboarding_indexes
from jarvis_common.mongo import Group as GroupDocument, Onboarding

from .auth import admin, current
from .core import cfg, db, deleted, decrypt, digest, encrypt, events, mongo, now
from .enrollment import active, defaults, enroll, first_match, presets, scope
from .credentials import credential_status
from .invitations import queue
from .channels import deliver, conversation_prompt

router = APIRouter()


class Group(BaseModel):
    system_prompt: str = Field(min_length=1, max_length=16000)
    priority: int = Field(default=100, ge=1, le=1000000)
    enabled: bool
    platforms: list[Literal['slack', 'mattermost', 'jabber']]


@router.get('/groups')
def groups(user=Depends(admin)):
    return [dict(group_id=g['group_id'], system_prompt=decrypt(g['prompt']), enabled=g['enabled'],
                 platforms=g['platforms'], priority=g.get('priority', 100)) for g in presets()]


@router.get('/discovery')
def discovery(user=Depends(admin)):
    enrolled = set(db.enrollments.distinct('_id', scope()))
    people = [dict(id=p['_id'], label=decrypt(p['label']), subject=decrypt(p['subject']))
              for p in db.people.find({**scope(), 'expires': {'$gt': now()}}) if p['_id'] not in enrolled]
    return dict(groups=[dict(id=r['group_id'], name=r['name']) for r in
                        db.discovered_groups.find(scope()).sort('name', 1)], people=people)


@router.put('/groups/{group_id:path}', status_code=204)
def save_group(group_id: str, data: Group, user=Depends(admin)):
    if not data.system_prompt.strip() or not group_id.strip() or len(group_id) > 512 or group_id in ('.', '..'):
        raise HTTPException(422, 'Invalid group')
    preset: GroupDocument = {
        **scope(), 'group_id': group_id, 'enabled': data.enabled, 'priority': data.priority,
        'prompt': encrypt(data.system_prompt), 'platforms': sorted(set(data.platforms))
    }
    db.groups.replace_one({**scope(), 'group_id': group_id}, preset, upsert=True)


@router.get('/overview/users')
def overview(q: str = '', filter: Literal['total', 'active', 'inactive', 'invited', 'walk_in'] = 'total',
             offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500), user=Depends(admin)):
    cutoff = now() - timedelta(days=7)
    needle = q.strip().casefold()
    enabled = {g['group_id'] for g in presets() if g['enabled']}
    counts = dict(total=0, active=0, inactive=0, invited=0, walk_in=0)
    rows = []
    for person in db.people.find(scope(), {'label': 1, 'groups': 1, 'last_activity_at': 1}):
        name = decrypt(person['label'])
        if needle not in name.casefold():
            continue
        stamp = person.get('last_activity_at')
        bucket = 'invited' if not stamp else 'active' if stamp >= cutoff else 'inactive'
        groups = decrypt(person['groups']) if person.get('groups') else []
        walk_in = bool(stamp and enabled.isdisjoint(groups))
        counts['total'] += 1
        counts[bucket] += 1
        counts['walk_in'] += int(walk_in)
        if filter in ('total', bucket) or (filter == 'walk_in' and walk_in):
            rows.append(dict(id=person['_id'], name=name, last_activity_at=stamp))
    rows.sort(key=lambda row: (row['name'].casefold(), row['id']))
    return dict(counts=counts, users=rows[offset:offset + limit], total=len(rows))


class RepeatOnboarding(BaseModel):
    user_ids: list[str] = Field(min_length=1, max_length=500)


def repeat_one(uid, session):
    person = db.people.find_one({'_id': uid, **scope()}, session=session)
    if (not person or person['expires'] <= now() or not person.get('groups')
            or person['source'] != ('gs' if cfg.gs_enabled else 'login')):
        return 'unavailable', 'Current membership unavailable. Refresh the directory or sign in again.'
    winner = first_match(set(decrypt(person['groups'])), presets(session))
    if not winner:
        return 'no_match', 'No enabled group matches this user.'
    db.enrollments.update_one({'_id': uid}, {'$setOnInsert': defaults(uid, winner)},
                              upsert=True, session=session)
    queued = queue(uid, winner['platforms'], session)
    if not queued:
        return 'no_recipient', 'No enabled service or unique verified directory email.'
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
    preset_id: str


@router.post('/onboarding/direct', status_code=202)
def direct(data: Direct, user=Depends(admin)):
    person = db.people.find_one({'_id': data.uid, **scope(), 'expires': {'$gt': now()}})
    preset = db.groups.find_one({**scope(), 'group_id': data.preset_id})
    if not person or not preset:
        raise HTTPException(404, 'Choose a current directory user and preset')
    if not enroll(data.uid, preset, manual=True):
        raise HTTPException(409, 'Already onboarded or pending')
    return {'status': 'pending'}


@router.get('/onboarding')
def onboarding(user=Depends(current)):
    uid = user['id']
    if not db.enrollments.find_one({'_id': uid, **scope()}, {'_id': 1}):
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


def provision(chat, defaults, uid, subject):
    if deleted(uid):
        return
    binding = uid
    # Match only the immutable subject on the deployment's sole OpenID provider.
    owners = list(chat.users.find({'provider': 'openid', 'openidId': subject},
                                  {'_id': 1, 'tenantId': 1}).limit(2))
    if len(owners) != 1:
        db.onboarding.delete_one({'_id': binding})
        return
    owner = str(owners[0]['_id'])
    existing = db.onboarding.find_one({'_id': binding, 'owner': owner})
    if existing:
        # Backfill older bindings without rewriting their conversations or user turns.
        update = {'verified_until': defaults['valid_until']}
        if not existing.get('subject') or existing.get('verified_until', now()) <= now():
            update.update(subject=encrypt(subject), sync_pending=True)
        db.onboarding.update_one({'_id': binding, 'owner': owner},
                                 {'$set': update})
        return
    # Preserve a prior welcome chat only after matching its actual owner and tenant.
    legacy = db.onboarding.find({'org': cfg.org_id, 'uid': uid, 'owner': owner,
                                 'group': {'$exists': True}}).sort('_id', 1)
    for previous in legacy:
        cid = previous['url'].rsplit('/', 1)[-1]
        if chat.conversations.find_one({'conversationId': cid, 'user': owner,
                                        'tenantId': owners[0].get('tenantId')}, {'_id': 1}):
            break
    else:
        cid = None
    reuse = bool(cid)
    cid = cid or str(uuid5(NAMESPACE_URL, 'jarvis:onboarding:' + binding + ':' + owner))
    mid = str(uuid5(NAMESPACE_URL, 'jarvis:welcome:' + binding + ':' + owner))
    prompt = conversation_prompt(defaults)
    instant = now()
    welcome = ('Welcome! Which messaging platform would you like to connect? '
               'Enter credentials only in the [secure setup form](' + cfg.public_url + '/#connections).')
    if defaults.get('suggestions'):
        names = {'slack': 'Slack', 'mattermost': 'Mattermost', 'jabber': 'Jabber via Alfred'}
        welcome += ' Suggested connections: ' + ', '.join(names[k] for k in defaults['suggestions']) + '.'
    scope = {'conversationId': cid, 'user': owner, 'tenantId': owners[0].get('tenantId')}
    if chat.conversations.find_one({'conversationId': cid, '$nor': [scope]}, {'_id': 1}):
        raise ValueError('Conversation scope changed')
    if not reuse:
        # Seed only an owner-bound chat. Reconciliation never rewrites existing user turns.
        chat.conversations.update_one(scope, {
            '$setOnInsert': {'createdAt': instant, 'updatedAt': instant, 'title': 'Getting started',
                             'endpoint': cfg.librechat_endpoint, 'model': cfg.librechat_model,
                             **({'endpointType': 'custom'} if cfg.librechat_endpoint == 'LiteLLM' else {}),
                             'isArchived': False, 'messages': []},
            '$set': {'promptPrefix': prompt, 'mcpServers': ['workspace']}
        }, upsert=True)
        message = chat.messages.find_one_and_update({**scope, 'messageId': mid},
            {'$setOnInsert': dict(parentMessageId='00000000-0000-0000-0000-000000000000',
                                 sender='Assistant', isCreatedByUser=False, model=cfg.librechat_model,
                                 endpoint=cfg.librechat_endpoint, createdAt=instant, updatedAt=instant,
                                 text=welcome, content=[{'type': 'text', 'text': welcome}])},
            upsert=True, return_document=True)
        chat.conversations.update_one(scope,
                                       {'$addToSet': {'messages': message['_id']}})
    binding_doc: Onboarding = {
        '_id': binding, 'org': cfg.org_id, 'uid': uid, 'owner': owner, 'issuer': cfg.oidc_issuer,
        'prompt': defaults['prompt'],
        'subject': encrypt(subject), 'sync_pending': True,
        'verified_until': defaults['valid_until'], 'url': cfg.librechat_url + '/c/' + cid,
    }
    if deleted(uid):
        return
    db.onboarding.replace_one({'_id': binding}, binding_doc, upsert=True)
    db.enrollments.update_one({'_id': uid}, {'$unset': {'suggestions': ''}})
    # No history is removed. Retire only superseded routing metadata.
    db.onboarding.delete_many({'org': cfg.org_id, 'uid': uid, 'owner': owner,
                               'group': {'$exists': True}})


def enroll_synced_people():
    """Consume complete GS snapshots. The enrollment insert arbitrates worker replicas."""
    ordered = presets()
    if not any(group['enabled'] for group in ordered):
        return
    enrolled = set(db.enrollments.distinct('_id', scope()))
    for person in db.people.find({**scope(), 'source': 'gs', 'expires': {'$gt': now()}},
                                 {'groups': 1, 'subject': 1}):
        uid = person['_id']
        if uid in enrolled or digest(cfg.org_id, cfg.oidc_issuer, decrypt(person['subject'])) != uid:
            continue
        winner = first_match(set(decrypt(person['groups'])), ordered)
        if winner:
            enroll(uid, winner)


def reconcile(chat):
    if cfg.gs_enabled:
        enroll_synced_people()
    source = 'gs' if cfg.gs_enabled else 'login'
    for row in db.enrollments.find(scope()):
        uid = row['_id']
        person = db.people.find_one({'_id': uid, **scope(), 'source': source, 'expires': {'$gt': now()}})
        if not person:
            db.onboarding.update_one({'_id': uid}, {'$set': {'verified_until': now()}})
            continue
        try:
            subject = decrypt(person['subject'])
            if digest(cfg.org_id, cfg.oidc_issuer, subject) != uid:
                raise ValueError('Invalid subject')
            row.update(valid_until=person['expires'])
            provision(chat, row, uid, subject)
        except Exception:
            events.add(1, {'operation': 'onboarding_deferred'})


def delivery_loop(chat):
    while True:
        try:
            deliver(chat)
        except Exception:
            events.add(1, {'operation': 'channel_queue_deferred'})
        time.sleep(2)


def monitor():
    if not all((cfg.librechat_url, cfg.librechat_mongo_url, cfg.librechat_endpoint,
                cfg.librechat_model, cfg.oidc_issuer)):
        raise SystemExit('Incomplete onboarding settings')
    chat = MongoClient(cfg.librechat_mongo_url.get_secret_value(),
                       serverSelectionTimeoutMS=8000).get_default_database()
    onboarding_indexes(db)
    db.groups.update_many({**scope(), 'members': {'$exists': True}},
        {'$unset': {key: '' for key in ('members', 'ims', 'identity_since', 'claims',
                                        'sso_revision', 'valid_until', 'revision')}})
    Thread(target=delivery_loop, args=(chat,), daemon=True, name='channel-delivery').start()
    while True:
        try:
            reconcile(chat)
        except Exception:
            events.add(1, {'operation': 'onboarding_error'})
            print('Onboarding reconciliation deferred', flush=True)
        time.sleep(cfg.onboarding_interval)
