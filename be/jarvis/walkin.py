"""Verified direct senders can enroll before a LibreChat route exists."""
import re
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from jarvis_common.codec import is_telegram_address, ldap_uid, normalize_email, telegram_uid

from .core import cfg, db, decrypt, encrypt, now
from .enrollment import activity, choose, enroll
from .identity import canonical, canonical_email, policy_namespace, reserve


def lifecycle_starts(uids, session):
    if not uids:
        return {}
    selector = {'org': cfg.org_id, '_id': {'$in': list(uids)}}
    starts = {}
    for collection, fields in ((db.people, ('discovered_at', 'activity_since')),
                               (db.enrollments, ('enrolled_at',))):
        for row in collection.find(selector, {field: 1 for field in fields}, session=session):
            for field in fields:
                stamp = row.get(field)
                if stamp:
                    # MongoDB stores milliseconds. Only posts after the reset count.
                    if field == 'activity_since':
                        stamp += timedelta(milliseconds=1)
                    starts[row['_id']] = max(stamp, starts.get(row['_id'], stamp))
    return starts


def direct_since(activation, peer, invitation, start=None):
    # A fresh lifecycle bounds all history, including replies before identity refresh.
    if start is not None:
        return max(datetime.fromisoformat(activation), start).isoformat()
    # A refreshed connector snapshot can be newer than the reply it must read.
    cutoff = datetime.fromisoformat(peer['since']) if peer else None
    if invitation and invitation.get('status') in ('initiated', 'success') and invitation.get('updated_at'):
        issued = invitation['updated_at']
        cutoff = min(cutoff, issued) if cutoff else issued
    return max(datetime.fromisoformat(activation), cutoff).isoformat() if cutoff else activation


def sender(data, policy, peers, pattern):
    native = data.sender
    if (native == policy['account'] or not re.fullmatch(pattern, native)
            or (policy['platform'] == 'jabber' and native.split('@')[-1] in policy.get('muc_domains', []))):
        raise HTTPException(403, 'Invalid direct sender')
    peer = peers.get(native)
    if policy['platform'] == 'telegram' and peer and peer['email'] is None:
        uid = telegram_uid(cfg.org_id, native)
        if peer['uid'] != uid:
            raise HTTPException(403, 'Telegram identity mismatch')
        return uid, None
    email = normalize_email(data.verified_email if data.verified_email is not None
                            else peer['email'] if peer else None)
    if is_telegram_address(email):
        raise HTTPException(403, 'Invalid direct sender')
    try:
        uid = ldap_uid(cfg.org_id, email)
    except ValueError:
        raise HTTPException(403, 'Unverified direct sender') from None
    if ((policy['platform'] == 'teams' and email == policy['account'])
            or (peer and (peer['uid'] != uid or peer['email'] != email))
            or any(key != native and value['uid'] == uid for key, value in peers.items())):
        raise HTTPException(403, 'Conflicting direct identity')
    return uid, email


# This default must match the UI placeholder, supplied via default_message.
DEFAULT_WALK_IN_ERROR = 'We couldn’t onboard you automatically. Please contact your administrator for access.'


def error_override(session=None):
    row = db.walk_in_errors.find_one({'_id': cfg.org_id}, session=session)
    message = decrypt(row['message']) if row and row.get('message') else ''
    return message if message.strip() else ''


def receive(uid, email, policy, data, session, occurred) -> tuple[bool, str]:
    """Return whether this DM created the enrollment and any walk-in error."""
    reserve(uid, policy_namespace(policy), data.sender, session)
    key = {'_id': uid, 'org': cfg.org_id}
    person = db.people.find_one(key, session=session)
    instant = now()
    if email is None:
        if (policy['platform'] != 'telegram' or uid != telegram_uid(cfg.org_id, data.sender)
                or person and (person['source'] != 'telegram' or not canonical(person))):
            raise HTTPException(403, 'Telegram identity mismatch')
        if not person:
            person = dict(key, source='telegram', discovered_at=occurred, telegram_peer=encrypt(data.sender),
                          label=encrypt('Telegram ' + data.sender), groups=encrypt([]),
                          expires=datetime(9999, 1, 1, tzinfo=timezone.utc))
            db.people.insert_one(person, session=session)
    elif person and (person['source'] not in ('gs', 'walk_in')
                     or (person.get('email') and canonical_email(person) != email)):
        raise HTTPException(409, 'Conflicting directory identity')
    elif person and person['expires'] > instant and not person.get('email'):
        raise HTTPException(409, 'Missing directory identity')
    elif not person or person['expires'] <= instant:
        # Direct evidence supplies identity only. Never revive expired group evidence.
        discovered = (person or {}).get('discovered_at', occurred)
        person = dict(key, source='walk_in', discovered_at=discovered, label=encrypt(email), email=encrypt(email),
                      groups=encrypt([]), expires=datetime(9999, 1, 1, tzinfo=timezone.utc))
        db.people.update_one(key, {'$set': {k: v for k, v in person.items() if k not in key}},
                             upsert=True, session=session)
    db.users.update_one({'_id': uid, 'org_id': cfg.org_id}, {'$setOnInsert': {'org_id': cfg.org_id}},
                        upsert=True, session=session)
    activity(uid, session, occurred)
    if not db.enrollments.find_one(key, {'_id': 1}, session=session):
        cohort = choose(person, session, walk_in_reply=True)
        if not cohort:
            return False, error_override(session) or DEFAULT_WALK_IN_ERROR
        groups = decrypt(person['groups']) if person['source'] == 'gs' and person.get('groups') else []
        default = not any(g is not None and g in groups for g in cohort['group_ids'])
        return enroll(uid, cohort, session=session, triggered_at=occurred, default_walk_in=default), ''
    return False, ''


def check_time(value, since):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.utcoffset() != timedelta(0) or stamp > now() + timedelta(minutes=1):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(422, 'Expected UTC message timestamp') from None
    if stamp < datetime.fromisoformat(since):
        raise HTTPException(403, 'Message predates direct eligibility')
    return stamp
