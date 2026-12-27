"""Select a cohort once. Never retain its identity in a user's account."""
from pymongo.errors import DuplicateKeyError

from jarvis_common.mongo import Enrollment

from .core import cfg, db, decrypt, encrypt, now, tracer
from .identity import chat_bound, directory_email, standalone


def scope():
    return {'org': cfg.org_id}


def cohorts(session=None):
    return list(db.cohorts.find(scope(), session=session).sort('priority', 1))


def first_match(groups, candidates):
    memberships = set(groups)
    matches = (row for row in candidates
               if any(group is not None and group in memberships for group in row['group_ids']))
    return min(matches, key=lambda row: row['priority'], default=None)


def choose(person, session=None, candidates=None, *, walk_in_reply=False):
    groups = decrypt(person['groups']) if person['source'] == 'gs' and person.get('groups') else []
    rows = cohorts(session) if candidates is None else candidates
    winner = first_match(groups, rows)
    if winner or not walk_in_reply:
        return winner
    return min((row for row in rows if None in row['group_ids']),
               key=lambda row: row['priority'], default=None)


def defaults(uid: str, cohort) -> Enrollment:
    return {'_id': uid, 'org': cfg.org_id, 'enrolled_at': now(), 'prompt': encrypt(decrypt(cohort['prompt'])),
            'suggestions': cohort['platforms']}


def enroll(uid, cohort, manual=False, session=None, *, triggered_at=None, default_walk_in=False):
    data = defaults(uid, cohort)
    if triggered_at is not None:
        data['default_walk_in'] = default_walk_in
        # A batch of walk-in DMs can all predate the worker's receipt of the first.
        data['enrolled_at'] = triggered_at
    if not manual:
        data['pending_invitation'] = {'onboarding_message': cohort['onboarding_message']}
    try:
        result = db.enrollments.update_one({'_id': uid}, {'$setOnInsert': data}, upsert=True, session=session)
    except DuplicateKeyError:
        if session is not None:
            raise
        return False
    if result.upserted_id is None:
        return False
    with tracer.start_as_current_span('jarvis.onboarding') as span:
        span.add_event('cohort.applied', {'user.id': uid, 'manual': manual})
    return True


def activity(uid, session, stamp):
    # Delayed room messages can still belong in other members' histories.
    # Only the sender's activity is subject to their repeat-onboarding cutoff.
    db.people.update_one(
        {'_id': uid, 'org': cfg.org_id, 'source': {'$in': ['gs', 'walk_in', 'telegram']},
         '$or': [{'activity_since': {'$exists': False}}, {'activity_since': {'$lt': stamp}}]},
        {'$max': {'last_activity_at': stamp}}, session=session)


def active(uid, session=None):
    return active_account(uid, session)[0]


def active_account(uid, session=None):
    row = db.onboarding.find_one({'_id': uid, **scope(), 'verified_until': {'$gt': now()}}, session=session)
    if row and row['uid'] == uid and chat_bound(uid, row['owner'], session):
        email = directory_email(uid, session)
        if email or standalone(uid, session):
            return row, email
    return None, None
