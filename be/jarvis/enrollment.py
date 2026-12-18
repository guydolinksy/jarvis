"""Select a preset once. Never retain its identity in a user's account."""
from pymongo.errors import DuplicateKeyError

from .core import cfg, db, decrypt, digest, encrypt, now, tracer


def scope():
    return {'org': cfg.org_id, 'issuer': cfg.oidc_issuer}


def catalogue(group_id, label=None):
    if not isinstance(group_id, str) or not group_id or len(group_id) > 512:
        return
    db.discovered_groups.update_one({'_id': digest(cfg.org_id, cfg.oidc_issuer, group_id)},
        {'$set': {**scope(), 'group_id': group_id, 'name': label or group_id, 'seen': now()}}, upsert=True)


def presets(session=None):
    return sorted(db.groups.find(scope(), session=session), key=lambda g: (g.get('priority', 100), g['group_id']))


def first_match(groups, ordered):
    return next((g for g in ordered if g['enabled'] and g['group_id'] in groups), None)


def defaults(preset):
    return {**scope(), 'prompt': encrypt(decrypt(preset['prompt'])), 'suggestions': preset['platforms']}


def enroll(uid, preset, manual=False):
    data = defaults(preset)
    if not manual:
        # The API owns the channel credentials. Keep this independent of the
        # suggestions removed by the LibreChat provisioning worker.
        data['pending_invitation'] = preset['platforms']
    try:
        result = db.enrollments.update_one({'_id': uid}, {'$setOnInsert': data}, upsert=True)
    except DuplicateKeyError:
        return False
    if result.upserted_id is None:
        return False
    with tracer.start_as_current_span('jarvis.onboarding') as span:
        span.add_event('preset.applied', {'group.id': preset['group_id'],
                                         'user.id': uid, 'manual': manual})
    return True


def observe(subject, label, expires, source, groups, ims=None):
    uid = digest(cfg.org_id, cfg.oidc_issuer, subject)
    data = dict(**scope(), subject=encrypt(subject), label=encrypt(label or subject),
                expires=expires, source=source, groups=encrypt(sorted(set(groups))))
    if ims is None:
        data.update(ims=None, since=None)
    else:
        old = db.people.find_one({'_id': uid})
        same = old and old['expires'] > now() and old.get('ims') and decrypt(old['ims']) == ims
        data.update(ims=encrypt(ims), since=old['since'] if same else now().isoformat())
    db.people.update_one({'_id': uid}, {'$set': data}, upsert=True)
    return uid


def login_discovery(subject, label, groups, expires):
    uid = digest(cfg.org_id, cfg.oidc_issuer, subject)
    if cfg.scim_managed or cfg.directory_url:
        db.people.update_one({'_id': uid}, {'$setOnInsert': {
            **scope(), 'label': encrypt(label), 'subject': encrypt(subject),
            'source': 'login', 'expires': expires, 'groups': encrypt([])},
            '$max': {'last_activity_at': now()}}, upsert=True)
        return
    observe(subject, label, expires, 'login', groups)
    activity(uid)
    for name in set(groups):
        catalogue(name)
    preset = first_match(set(groups), presets())
    if preset and not db.enrollments.find_one({'_id': uid}, {'_id': 1}):
        enroll(uid, preset)


def activity(uid, session=None, stamp=None):
    db.people.update_one({'_id': uid, **scope()}, {'$max': {'last_activity_at': stamp or now()}},
                         session=session)


def active(uid, session=None):
    return db.onboarding.find_one({'_id': uid, **scope(), 'verified_until': {'$gt': now()}},
                                  session=session)
