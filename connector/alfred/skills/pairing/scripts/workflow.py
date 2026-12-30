"""Pairing lifecycle and current device authorization."""
from datetime import datetime, timedelta
from secrets import choice, token_urlsafe

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from jarvis.core import cfg, db, digest, mongo, now
from jarvis_common.mongo import ActiveAlfredDevice, PendingAlfredDevice

PAIR_SECONDS = 600
ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def _lifetime(instant):
    return {'renew_after': instant + timedelta(days=60),
            'credential_expires_at': instant + timedelta(days=90)}


def _status(row):
    return {**_summary(row), 'renew_after': row.get('renew_after'),
            'credential_expires_at': row.get('credential_expires_at')}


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


def _lock_session(uid, session_hash, session):
    # Serialize with logout and account deletion, both of which delete this session.
    result = db.sessions.update_one(
        {'_id': session_hash, 'org': cfg.org_id,
         'user': uid, 'expires': {'$gt': now()}},
        {'$inc': {'alfred_registrations': 1}}, session=session)
    if not result.matched_count:
        raise HTTPException(401, 'Sign in required')


def issue_code(uid, session_hash):
    code = ''.join(choice(ALPHABET) for _ in range(20))

    def issue(session):
        _lock_session(uid, session_hash, session)
        expires = now() + timedelta(seconds=PAIR_SECONDS)
        result = db.users.update_one(
            {'_id': uid, 'org_id': cfg.org_id, 'profile': {'$exists': True}},
            {'$set': {'alfred_pairing': {'code_hash': digest(code), 'expires': expires}}},
            session=session)
        if not result.matched_count:
            raise HTTPException(401, 'Account unavailable')
        return {'code': '-'.join(code[i:i+4] for i in range(0, 20, 4)), 'expires_at': expires}

    with mongo.start_session() as session:
        return session.with_transaction(issue)


def cancel_code(uid):
    db.users.update_one({'_id': uid, 'org_id': cfg.org_id}, {'$unset': {'alfred_pairing': ''}})


def _fresh(token_hash, session):
    # The unique token index handles concurrent assignments. Also reject
    # previously rotated credentials while their device remains paired.
    if db.alfred_devices.find_one({'$or': [{'token_hash': token_hash},
                                           {'retired_token_hashes': token_hash}]}, {'_id': 1}, session=session):
        raise HTTPException(409, 'A fresh credential is required')


def _assign(callback):
    try:
        with mongo.start_session() as session:
            return session.with_transaction(callback)
    except DuplicateKeyError:
        raise HTTPException(409, 'A fresh credential is required') from None


def redeem(code, name, token_hash):
    normalized = code.replace(' ', '').replace('-', '')
    if not normalized.isascii() or len(normalized) != 20 or any(c not in ALPHABET for c in normalized.upper()):
        raise HTTPException(404, 'Pairing code unavailable')
    if normalized.upper() in name.replace(' ', '').replace('-', '').upper():
        raise HTTPException(422, 'Invalid device name')
    code_hash = digest(normalized.upper())

    def consume(session):
        instant = now()
        owner = db.users.find_one_and_update(
            {'org_id': cfg.org_id, 'profile': {'$exists': True},
             'alfred_pairing.code_hash': code_hash, 'alfred_pairing.expires': {'$gt': instant}},
            {'$unset': {'alfred_pairing': ''}}, projection={'_id': 1}, session=session)
        if not owner:
            raise HTTPException(404, 'Pairing code unavailable')
        _fresh(token_hash, session)
        row = ActiveAlfredDevice(_id=token_urlsafe(24), org=cfg.org_id, uid=owner['_id'],
                                 name=name, token_hash=token_hash, created_at=instant, **_lifetime(instant))
        db.alfred_devices.insert_one(row, session=session)
        return _status(row)

    return _assign(consume)


def renew(old_hash, new_hash):
    def replace(session):
        device = require_active(lookup(old_hash, session), session)
        _fresh(new_hash, session)
        row = db.alfred_devices.find_one_and_update(
            {**active_scope(device['uid'], device['_id']), **live_credential(), 'token_hash': old_hash},
            {'$set': {'token_hash': new_hash, **_lifetime(now())},
             '$push': {'retired_token_hashes': old_hash}, '$unset': {'relay': ''}},
            return_document=ReturnDocument.AFTER, session=session)
        if not row:
            raise HTTPException(403, 'Permission denied')
        return _status(row)

    return _assign(replace)


def register(state, uid, session_hash):
    def activate(session):
        _lock_session(uid, session_hash, session)
        instant = now()
        row = db.alfred_devices.find_one_and_update(
            _pending(state),
            {'$set': {'uid': uid, 'created_at': instant, **_lifetime(instant)},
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


def lookup(token_hash, session=None):
    row = db.alfred_devices.find_one(
        {'org': cfg.org_id, 'token_hash': token_hash},
        {'org': 1, 'uid': 1, 'created_at': 1, 'name': 1, 'expires': 1,
         'token_hash': 1, 'credential_expires_at': 1, 'renew_after': 1}, session=session)
    if not row:
        raise HTTPException(403, 'Permission denied')
    return row


def live_credential():
    return {'$or': [{'credential_expires_at': {'$gt': now()}, 'renew_after': {'$type': 'date'}},
                    {'credential_expires_at': {'$exists': False}, 'renew_after': {'$exists': False}}]}


def require_active(row, session=None):
    """Resolve the owner from an active device, without accepting a browser session."""
    if 'credential_expires_at' in row or 'renew_after' in row:
        if (not isinstance(row.get('renew_after'), datetime)
                or not isinstance(row.get('credential_expires_at'), datetime)
                or row['credential_expires_at'] <= now()):
            raise HTTPException(403, 'Permission denied')
    if ('expires' in row or not row.get('uid') or not row.get('created_at')
            or not db.users.find_one({'_id': row['uid'], 'org_id': cfg.org_id,
                                      'profile': {'$exists': True}}, {'_id': 1}, session=session)):
        raise HTTPException(403, 'Permission denied')
    return row


def status(row):
    if 'uid' not in row and row.get('expires') and row['expires'] > now():
        return None
    return _status(require_active(row))


def active_scope(uid, device_id):
    return {'_id': device_id, 'org': cfg.org_id, 'uid': uid,
            'expires': {'$exists': False}, 'created_at': {'$exists': True}}
