"""Select a preset once. Never retain its identity in a user's account."""
from pymongo.errors import DuplicateKeyError

from jarvis_common.mongo import Enrollment, Group, Person

from .core import cfg, db, deleted, decrypt, digest, encrypt, now, tracer


def scope():
    return {'org': cfg.org_id, 'issuer': cfg.oidc_issuer}


def catalogue(group_id, label=None, session=None):
    if not isinstance(group_id, str) or not group_id or len(group_id) > 512:
        return
    db.discovered_groups.update_one({'_id': digest(cfg.org_id, cfg.oidc_issuer, group_id)},
        {'$set': {**scope(), 'group_id': group_id, 'name': label or group_id, 'seen': now()}}, upsert=True, session=session)


def presets(session=None) -> list[Group]:
    return sorted(db.groups.find(scope(), session=session), key=lambda g: (g.get('priority', 100), g['group_id']))


def first_match(groups, ordered: list[Group]) -> Group | None:
    return next((g for g in ordered if g['enabled'] and g['group_id'] in groups), None)


def defaults(uid: str, preset: Group) -> Enrollment:
    return {'_id': uid, **scope(), 'prompt': encrypt(decrypt(preset['prompt'])), 'suggestions': preset['platforms']}


def enroll(uid, preset, manual=False, session=None):
    if deleted(uid, session):
        return False
    data = defaults(uid, preset)
    if not manual:
        # The API owns the channel credentials. Keep this independent of the
        # suggestions removed by the LibreChat provisioning worker.
        data['pending_invitation'] = preset['platforms']
    try:
        result = db.enrollments.update_one({'_id': uid}, {'$setOnInsert': data}, upsert=True, session=session)
    except DuplicateKeyError:
        if session is not None:
            raise
        return False
    if result.upserted_id is None:
        return False
    with tracer.start_as_current_span('jarvis.onboarding') as span:
        span.add_event('preset.applied', {'group.id': preset['group_id'],
                                         'user.id': uid, 'manual': manual})
    return True


def observe(subject, label, expires, groups, email, session):
    uid = digest(cfg.org_id, cfg.oidc_issuer, subject)
    data = Person(_id=uid, **scope(), subject=encrypt(subject), label=encrypt(label or subject),
                expires=expires, source='login', groups=encrypt(sorted(set(groups))))
    data['email'] = encrypt(email) if email else None
    db.people.update_one({'_id': uid}, {'$set': {k: v for k, v in data.items() if k != '_id'}}, upsert=True, session=session)
    return uid


def login_discovery(subject, label, groups, expires, email, session):
    uid = digest(cfg.org_id, cfg.oidc_issuer, subject)
    if cfg.gs_enabled:
        db.people.update_one({'_id': uid}, {'$setOnInsert': {
            **scope(), 'label': encrypt(label), 'subject': encrypt(subject),
            'source': 'login', 'expires': expires, 'groups': encrypt([])},
            '$max': {'last_activity_at': now()}}, upsert=True, session=session)
        return
    observe(subject, label, expires, groups, email, session)
    activity(uid, session)
    for name in set(groups):
        catalogue(name, session=session)
    preset = first_match(set(groups), presets(session))
    if preset:
        enroll(uid, preset, session=session)


def activity(uid, session=None, stamp=None):
    db.people.update_one({'_id': uid, **scope()}, {'$max': {'last_activity_at': stamp or now()}},
                         session=session)


def active(uid, session=None):
    if deleted(uid, session):
        return None
    return db.onboarding.find_one({'_id': uid, **scope(), 'verified_until': {'$gt': now()}},
                                  session=session)

def directory(session=None):
    """Only unique addresses from the active authoritative source may be mapped."""
    source = 'gs' if cfg.gs_enabled else 'login'
    query = {**scope(), 'source': source, 'expires': {'$gt': now()}, 'email': {'$ne': None}}
    addresses, duplicates = {}, set()
    for person in db.people.find(query, {'subject': 1, 'email': 1}, session=session):
        email = decrypt(person['email'])
        if not isinstance(email, str) or email.count('@') != 1 or not all(email.split('@')) or any(
                c.isspace() or ord(c) < 32 for c in email):
            continue
        email = email.casefold()
        if email in addresses or digest(cfg.org_id, cfg.oidc_issuer, decrypt(person['subject'])) != person['_id']:
            duplicates.add(email)
        addresses[email] = person['_id']
    return {uid: email for email, uid in addresses.items() if email not in duplicates}
