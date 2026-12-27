"""Synchronous Jarvis-only removal. A repeated DELETE resumes cleanup."""
import re
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from pymongo.errors import PyMongoError

from . import storage
from .auth import admin
from .core import cfg, db, decrypt, digest, encrypt, mongo, now
from .identity import canonical, canonical_email

router = APIRouter()


class Confirmation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    confirm: str


def revoke(uid, session):
    key = {'_id': uid}
    db.sessions.delete_many({'org': cfg.org_id, 'user': uid}, session=session)
    db.users.delete_one({**key, 'org_id': cfg.org_id}, session=session)
    for collection in (db.memberships, db.enrollments, db.restrictions):
        collection.delete_one({**key, 'org': cfg.org_id}, session=session)
    bindings = {'org': cfg.org_id, 'uid': uid}
    db.connector_credentials.delete_many(bindings, session=session)
    db.telegram_links.delete_many(bindings, session=session)
    db.telegram_keyboards.delete_many(bindings, session=session)
    db.onboarding_actions.delete_many(bindings, session=session)
    owners = set(db.onboarding.distinct('owner', bindings, session=session))
    db.mcp_credentials.delete_one({'_id': uid, 'org': cfg.org_id}, session=session)
    db.onboarding.delete_many(bindings, session=session)
    for collection in (db.credential_sync, db.alfred, db.user_prompts, db.chat_policies):
        collection.delete_one({**key, 'org': cfg.org_id}, session=session)
    db.alfred.delete_many(bindings, session=session)
    db.alfred_devices.delete_many(bindings, session=session)
    db.mining.delete_many({'org': cfg.org_id, 'uid': uid}, session=session)
    db.pages.delete_many({'uid': uid}, session=session)
    db.scrapers.delete_many({'uid': uid}, session=session)
    for source in cfg.graph_sources:
        if source.user_id == uid:
            db.scrapers.delete_one({'_id': digest(cfg.org_id, source.source_id),
                                    'binding': digest(source.tenant, source.client_id, uid)}, session=session)
    for collection in (db.calendar_events, db.calendar_sync):
        collection.delete_many({'org': cfg.org_id, 'owner': uid}, session=session)
    db.resource_copies.delete_many({'org': cfg.org_id, 'owner': uid}, session=session)
    db.onboarding_outbox.delete_many({'org': cfg.org_id, 'uid': uid}, session=session)

    # The reverse slot identifies both opaque chat-owner reservations even
    # when an earlier deletion already removed the onboarding document.
    owner_slot = {'_id': digest('internal', cfg.org_id, 'chat-owner', uid),
                  'org': cfg.org_id, 'uid': uid}
    slot = db.identity_bindings.find_one(owner_slot, session=session)
    owner_keys = {digest(cfg.org_id, 'chat-owner', owner) for owner in owners}
    if slot:
        owner_keys.add(slot['key'])
    if owner_keys:
        db.identity_bindings.delete_many({**bindings, 'key': {'$in': list(owner_keys)}}, session=session)


@router.delete('/overview/users/{uid}', status_code=200)
def delete_user(uid: str, data: Confirmation, user=Depends(admin)):
    if not re.fullmatch('[0-9a-f]{64}', uid) or data.confirm != uid:
        raise HTTPException(422, 'Confirmation must match the selected user')
    if uid == user['id']:
        raise HTTPException(403, 'You cannot delete your own account')

    def sweep(session, *, finish=False):
        key = {'_id': uid, 'org': cfg.org_id}
        person = db.people.find_one(key, session=session)
        if not person:
            raise HTTPException(404, 'User unavailable')
        email = canonical_email(person)
        if not canonical(person):
            raise HTTPException(409, 'Identity mismatch')
        if email:
            db.actions.delete_many({'org_id': cfg.org_id, 'email': email}, session=session)
        elif person['source'] == 'telegram':
            peer = decrypt(person['telegram_peer'])
            for claim in db.telegram_links.find({'org': cfg.org_id, 'peer': {'$exists': True}},
                                                {'peer': 1}, session=session):
                if decrypt(claim['peer']) == peer:
                    db.telegram_links.delete_one({'_id': claim['_id']}, session=session)
        revoke(uid, session)
        channels(uid, session)
        # Keep the canonical person available for retries until search cleanup succeeds.
        if finish:
            db.people.delete_one(key, session=session)

    try:
        with mongo.start_session() as session:
            session.with_transaction(sweep)
            from .imports import remove_owner
            remove_owner(uid)
            storage.remove_owner(uid)
            # Also catch local writes admitted just before revocation.
            session.with_transaction(lambda tx: sweep(tx, finish=True))
    except (PyMongoError, httpx.HTTPError, RuntimeError, ValueError, KeyError):
        raise HTTPException(503, 'Jarvis cleanup incomplete. Retry DELETE with the same user ID.') from None
    return {'status': 'deleted'}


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
    # Finished group receipts own their private answer and any outstanding
    # destination claims, even if the original choice has since disappeared.
    onboarding = {'org': cfg.org_id, 'private_uid': uid, 'platform': 'email'}
    ids = db.channel_inbox.distinct('cid', onboarding, session=session)
    db.dm_sequences.delete_many({'_id': {'$in': ids}}, session=session)
    db.channel_inbox.delete_many({'org': cfg.org_id, 'private_uid': uid}, session=session)
    db.channel_inbox.delete_many(personal, session=session)
    db.chat_choices.delete_many(selector, session=session)
    affected = set()
    for link in db.dm_channels.find({}, session=session):
        if decrypt(link['target'])['uid'] != uid:
            continue
        key = {'_id': link['_id']}
        direct = {'org': cfg.org_id, 'channel': link['_id'], 'choice': {'$exists': False}}
        conversations = db.channel_inbox.distinct('cid', direct, session=session)
        affected.add(link['config_id'])
        db.channel_inbox.delete_many(direct, session=session)
        # Reset this service stream without retaining a user, native channel,
        # conversation, message ID or previous archive cursor.
        if link.get('source_scope') != 'alfred':
            db.dm_offsets.replace_one(key, {**key, 'config_id': link['config_id'],
                                            'read_start': now().isoformat(), 'cursor_hash': digest(None)},
                                      upsert=True, session=session)
        db.dm_sequences.delete_many({'_id': {'$in': [link['cid'], *conversations]}}, session=session)
        db.dm_channels.delete_one(key, session=session)
    for row in db.channel_routes.find({'org': cfg.org_id}, session=session):
        routes = decrypt(row['routes'])
        snapshot = decrypt(row['identities']) if row.get('identities') else {'peers': {}}
        peers = snapshot['peers']
        removed = {k for mapping in (routes, peers) for k, v in mapping.items() if v['uid'] == uid}
        if not removed and row['_id'] not in affected:
            continue
        for peer in removed:
            old = routes.pop(peer, None)
            peers.pop(peer, None)
            if old:
                db.onboarding_outbox.delete_many({'service': row['_id'], 'epoch': old['epoch']}, session=session)
        db.channel_routes.update_one({'_id': row['_id']}, {'$set': {
            'routes': encrypt(routes), 'identities': encrypt(snapshot), 'revision': uuid4().hex}}, session=session)
