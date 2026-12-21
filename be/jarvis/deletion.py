"""Revoke locally first. Retry only idempotent, scoped cleanup after commit."""
from datetime import timedelta
import re
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from pymongo import ReturnDocument

from jarvis_common.mongo import UserDeletion

from .auth import admin
from .core import cfg, db, decrypt, digest, encrypt, events, mongo, now
from .enrollment import scope

router = APIRouter()


class Confirmation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    confirm: str


def revoke(uid, session):
    key = {'_id': uid}
    db.sessions.delete_many({'org': cfg.org_id, 'user': uid}, session=session)
    db.users.delete_one({**key, 'org_id': cfg.org_id}, session=session)
    for collection in (db.people, db.memberships, db.enrollments):
        collection.delete_one({**key, **scope()}, session=session)
    db.onboarding.delete_many({**scope(), 'uid': uid}, session=session)
    for collection in (db.credential_sync, db.alfred, db.user_prompts, db.chat_policies):
        collection.delete_one({**key, 'org': cfg.org_id}, session=session)
    db.mining.delete_many({'org': cfg.org_id, 'uid': uid}, session=session)
    db.pages.delete_many({'uid': uid}, session=session)
    db.scrapers.delete_many({'uid': uid}, session=session)
    for source in cfg.graph_sources:
        if source.user_id == uid:
            db.scrapers.delete_one({'_id': digest(cfg.org_id, source.source_id),
                                    'binding': digest(source.tenant, source.client_id, uid)}, session=session)
    db.resource_copies.delete_many({**scope(), 'owner': uid}, session=session)
    db.onboarding_outbox.delete_many({**scope(), 'uid': uid}, session=session)


@router.delete('/overview/users/{uid}', status_code=202)
def delete_user(uid: str, data: Confirmation, user=Depends(admin)):
    if not re.fullmatch('[0-9a-f]{64}', uid) or data.confirm != uid:
        raise HTTPException(422, 'Confirmation must match the selected user')
    if uid == user['id']:
        raise HTTPException(403, 'You cannot delete your own account')
    if not cfg.jibre_url or not cfg.jibre_token:
        raise HTTPException(503, 'Chat cleanup is not configured')

    def begin(session):
        key = {'_id': uid, **scope()}
        if db.user_deletions.find_one(key, session=session):
            return
        person = db.people.find_one(key, session=session)
        if not person:
            raise HTTPException(404, 'User unavailable')
        subject = decrypt(person['subject'])
        if (not isinstance(subject, str) or not 1 <= len(subject) <= 255
                or digest(cfg.org_id, cfg.oidc_issuer, subject) != uid):
            raise HTTPException(409, 'Identity mismatch')
        bindings = list(db.onboarding.find({**scope(), 'uid': uid}, session=session))
        owners = {binding['owner'] for binding in bindings}
        if len(owners) > 1 or any(b.get('subject') and decrypt(b['subject']) != subject for b in bindings):
            raise HTTPException(409, 'Ambiguous chat identity')
        job = UserDeletion(_id=uid, **scope(), created=now(), status='pending', subject=person['subject'])
        if owners:
            owner = owners.pop()
            if not isinstance(owner, str) or not re.fullmatch('[0-9a-f]{24}', owner):
                raise HTTPException(409, 'Invalid chat identity')
            if db.onboarding.find_one({'org': cfg.org_id, 'owner': owner, 'uid': {'$ne': uid}}, session=session):
                raise HTTPException(409, 'Shared chat identity')
            job['owner'] = owner
        db.user_deletions.insert_one(job, session=session)
        revoke(uid, session)

    with mongo.start_session() as session:
        session.with_transaction(begin)
    return {'status': 'pending'}


def channels(uid, session):
    # Remove only this recipient's share of a group event. Other deliveries
    # still need the shared payload until the final reference is released.
    selector = {'org': cfg.org_id, 'uid': uid}
    choices = [r['_id'] for r in db.chat_choices.find(selector, {'_id': 1}, session=session)]
    personal = {'org': cfg.org_id, 'choice': {'$in': choices}}
    for item in db.channel_inbox.find({**personal, 'pending': True}, {'event': 1}, session=session):
        key = {'_id': item['event']}
        db.group_events.update_one({**key, 'remaining': {'$gt': 0}}, {'$inc': {'remaining': -1}}, session=session)
        db.group_events.update_one({**key, 'remaining': 0}, {'$unset': {'payload': ''}}, session=session)
    db.channel_inbox.delete_many(personal, session=session)
    db.chat_choices.delete_many(selector, session=session)
    for link in db.dm_channels.find({}, session=session):
        if decrypt(link['target'])['uid'] != uid:
            continue
        key = {'_id': link['_id']}
        db.channel_inbox.delete_many({'org': cfg.org_id, 'channel': link['_id'], 'cid': link['cid']},
                                     session=session)
        db.dm_offsets.delete_one({**key, 'epoch': link['epoch']}, session=session)
        db.dm_sequences.delete_one({'_id': link['cid']}, session=session)
        db.dm_channels.delete_one(key, session=session)
    for row in db.channel_routes.find({'org': cfg.org_id}, session=session):
        routes = decrypt(row['routes'])
        snapshot = decrypt(row['identities']) if row.get('identities') else {'peers': {}}
        peers = snapshot['peers']
        removed = {k for mapping in (routes, peers) for k, v in mapping.items() if v['uid'] == uid}
        if not removed:
            continue
        for peer in removed:
            old = routes.pop(peer, None)
            peers.pop(peer, None)
            if old:
                db.onboarding_outbox.delete_many({'service': row['_id'], 'epoch': old['epoch']}, session=session)
        db.channel_routes.update_one({'_id': row['_id']}, {'$set': {
            'routes': encrypt(routes), 'identities': encrypt(snapshot), 'revision': uuid4().hex}}, session=session)


def records(uid):
    # Unresolved ACLs and source delete receipts can have an empty users
    # projection, so inspect the encrypted body as well.
    sources = {f'mining:{platform}:{uid}' for platform in ('jabber', 'slack', 'mattermost')}
    for row in db.records.find({'org': cfg.org_id}):
        body = decrypt(row['body'])
        acl = body.get('access') or {}
        if uid not in row['users'] and uid not in acl.get('users', []) and body.get('source_id') not in sources:
            continue
        users = [v for v in row['users'] if v != uid]
        acl['users'] = [v for v in acl.get('users', []) if v != uid]
        if body.get('source_id') in sources or not (users or acl['users']):
            users, body = [], {}
        # Fence an indexer that already fetched the old ciphertext. Its old
        # lease cannot acknowledge the scrubbed revision.
        due = max(now(), row['due']) if row.get('lease') and row.get('due') else now()
        result = db.records.update_one({'_id': row['_id'], 'org': cfg.org_id, 'body': row['body'],
                                        'lease': row.get('lease')}, {
            '$set': {'users': users, 'body': encrypt(body), 'pending': True, 'due': due},
            '$addToSet': {'purging': uid}, '$unset': {'lease': ''}})
        if not result.matched_count:
            raise RuntimeError('Record changed during cleanup')


def process(job):
    uid = job['_id']
    key = {**scope(), '_id': uid, 'status': 'pending', 'retry_at': job['retry_at']}

    def sweep(session):
        if not db.user_deletions.find_one(key, session=session):
            return False
        revoke(uid, session)
        channels(uid, session)
        return True

    with mongo.start_session() as session:
        if not session.with_transaction(sweep):
            return
    # Let previously admitted onboarding and credential workers drain before
    # removing the native account. Their renewal paths now reject this UID.
    if now() < job['created'] + timedelta(minutes=3):
        records(uid)
        return
    if not job.get('chat_done'):
        subject = decrypt(job['subject'])
        if digest(cfg.org_id, cfg.oidc_issuer, subject) != uid:
            raise RuntimeError('Deletion subject mismatch')
        if not db.user_deletions.find_one({**key, 'retry_at': {'$eq': job['retry_at'], '$gt': now()}}):
            return
        response = httpx.request('DELETE', cfg.jibre_url + '/v1/users',
            headers={'Authorization': 'Bearer ' + cfg.jibre_token.get_secret_value()},
            json={'subject': subject, 'owner_id': job.get('owner')},
            timeout=60, follow_redirects=False, trust_env=False)
        if response.status_code != 204:
            raise RuntimeError('Chat cleanup pending')
        db.user_deletions.update_one(key, {'$set': {'chat_done': True}})
    # Sweep once more after the drain to include any concurrent producer
    # transaction admitted just before revocation.
    records(uid)
    if db.records.find_one({'org': cfg.org_id, 'purging': uid}, {'_id': 1}):
        return
    db.user_deletions.update_one(key, {'$set': {'status': 'deleted'}, '$unset': {
        'retry_at': '', 'subject': '', 'owner': '', 'chat_done': ''}})


def run(stop):
    while not stop.is_set():
        try:
            job = db.user_deletions.find_one_and_update(
                {**scope(), 'status': 'pending', '$or': [{'retry_at': {'$exists': False}},
                                                       {'retry_at': {'$lte': now()}}]},
                {'$set': {'retry_at': now() + timedelta(minutes=2)}},
                sort=[('created', 1)], return_document=ReturnDocument.AFTER)
            if job:
                process(job)
                continue
        except Exception:
            events.add(1, {'operation': 'user_deletion_deferred'})
        stop.wait(3)
