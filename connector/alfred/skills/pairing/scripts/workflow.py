"""Pairing lifecycle and current device authorization."""
from datetime import timedelta
from secrets import token_urlsafe

from fastapi import HTTPException
from pymongo import ReturnDocument

from jarvis.core import cfg, db, digest, mongo, now
from jarvis_common.mongo import PendingAlfredDevice

PAIR_SECONDS = 600


def _summary(row):
    return {'id': row['_id'], 'name': row['name'], 'created_at': row['created_at']}


def pair(name):
    state, credential = token_urlsafe(32), token_urlsafe(32)
    db.alfred_devices.insert_one(PendingAlfredDevice(
        _id=token_urlsafe(24), org=cfg.org_id, name=name,
        token_hash=digest(credential), state_hash=digest(state),
        expires=now() + timedelta(seconds=PAIR_SECONDS)))
    return {'state': state, 'credential': credential, 'expires_in': PAIR_SECONDS}


def _pending(state):
    return {'org': cfg.org_id, 'state_hash': digest(state),
            'uid': {'$exists': False}, 'expires': {'$gt': now()}}


def preview(state):
    row = db.alfred_devices.find_one(_pending(state), {'name': 1, 'expires': 1})
    if not row:
        raise HTTPException(404, 'Pairing request unavailable')
    return {'name': row['name'], 'expires_at': row['expires']}


def register(state, uid, session_hash):
    def activate(session):
        # Serialize with logout and account deletion, both of which delete this session.
        result = db.sessions.update_one(
            {'_id': session_hash, 'org': cfg.org_id,
             'user': uid, 'expires': {'$gt': now()}},
            {'$inc': {'alfred_registrations': 1}}, session=session)
        if not result.matched_count:
            raise HTTPException(401, 'Sign in required')
        row = db.alfred_devices.find_one_and_update(
            _pending(state),
            {'$set': {'uid': uid, 'created_at': now()},
             '$unset': {'expires': '', 'state_hash': ''}},
            return_document=ReturnDocument.AFTER, session=session)
        if not row:
            raise HTTPException(404, 'Pairing request unavailable')
        return _summary(row)

    with mongo.start_session() as session:
        return session.with_transaction(activate)


def devices(uid):
    rows = db.alfred_devices.find({'org': cfg.org_id, 'uid': uid},
                                  {'name': 1, 'created_at': 1}).sort('created_at', -1)
    return [_summary(row) for row in rows]


def revoke(id, uid):
    result = db.alfred_devices.delete_one({'org': cfg.org_id, 'uid': uid, '_id': id})
    if not result.deleted_count:
        raise HTTPException(404, 'Device unavailable')


def lookup(token_hash):
    row = db.alfred_devices.find_one(
        {'org': cfg.org_id, 'token_hash': token_hash},
        {'org': 1, 'uid': 1, 'created_at': 1, 'name': 1, 'expires': 1})
    if not row:
        raise HTTPException(403, 'Permission denied')
    return row


def require_active(row):
    """Resolve the owner from an active device, without accepting a browser session."""
    if ('expires' in row or not row.get('uid') or not row.get('created_at')
            or not db.users.find_one({'_id': row['uid'], 'org_id': cfg.org_id,
                                      'profile': {'$exists': True}}, {'_id': 1})):
        raise HTTPException(403, 'Permission denied')
    return row


def status(row):
    if 'uid' not in row and row.get('expires') and row['expires'] > now():
        return None
    return _summary(require_active(row))


def active_scope(uid, device_id):
    return {'_id': device_id, 'org': cfg.org_id, 'uid': uid,
            'expires': {'$exists': False}, 'created_at': {'$exists': True}}
