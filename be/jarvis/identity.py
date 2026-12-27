"""Organization-wide LDAP identity, separate from authentication and delivery IDs."""
from datetime import datetime
from functools import lru_cache

from bson import ObjectId
from fastapi import HTTPException
from pymongo.collation import Collation
from pymongo.errors import DuplicateKeyError

from jarvis_common.codec import is_telegram_address, ldap_uid, normalize_email, telegram_address, telegram_uid
from jarvis_common.mongo import IdentityBinding

from .core import cfg, db, decrypt, digest, now


def canonical_email(person):
    if person.get('source') not in ('gs', 'walk_in') or person['org'] != cfg.org_id or not person.get('email'):
        return None
    email = normalize_email(decrypt(person['email']))
    if is_telegram_address(email):
        return None
    try:
        uid = ldap_uid(cfg.org_id, email)
    except ValueError:
        return None
    return email if uid == person['_id'] else None


def canonical(person):
    if person.get('source') == 'telegram':
        return (person['org'] == cfg.org_id and not person.get('email') and bool(person.get('telegram_peer'))
                and telegram_uid(cfg.org_id, decrypt(person['telegram_peer'])) == person['_id'])
    return canonical_email(person) is not None


def standalone(uid, session=None):
    person = db.people.find_one({'org': cfg.org_id, '_id': uid, 'source': 'telegram',
                                 'expires': {'$gt': now()}}, session=session)
    return bool(person and canonical(person))


def owner_address(uid, session=None):
    """Only email-based downstream owner and key APIs use the synthetic address."""
    return directory_email(uid, session) or (telegram_address(uid) if standalone(uid, session) else None)


def directory(session=None):
    """Only current canonical people can supply a unique email match."""
    query = {'org': cfg.org_id, 'source': {'$in': ['gs', 'walk_in']}, 'expires': {'$gt': now()}, 'email': {'$ne': None}}
    matches = {}
    projection = {'org': 1, 'source': 1, 'email': 1}
    for person in db.people.find(query, projection, session=session):
        email = canonical_email(person)
        if not email:
            continue
        matches[email] = person['_id'] if email not in matches else None
    return {uid: email for email, uid in matches.items() if uid}


def policy_namespace(policy):
    platform, instance, config_id = policy['platform'], policy['instance'], policy['config_id']
    if platform == 'telegram':
        return ('connector', platform, instance, policy['account'], config_id)
    if platform == 'mattermost':
        from .mattermost import public_site
        instance = public_site(instance)
    return ('connector', platform, instance, config_id)


def slots(uid, namespace, external):
    # Forward prevents reuse after disappearance. Reverse prevents swapping the
    # account attached to an existing person. Jarvis deletion explicitly removes chat-owner slots.
    if (isinstance(namespace, tuple) and namespace[:2] == ('connector', 'telegram')
            and uid == telegram_uid(cfg.org_id, external)):
        namespace = ('connector', 'telegram-guest', *namespace[2:])
    key = digest(cfg.org_id, namespace, external)
    for slot in (digest('external', key), digest('internal', cfg.org_id, namespace, uid)):
        binding = IdentityBinding(_id=slot, org=cfg.org_id, uid=uid, key=key)
        if isinstance(namespace, tuple) and namespace[0] == 'connector':
            binding['config_id'] = namespace[-1]
        yield binding


def reserve(uid, namespace, external, session):
    for slot in slots(uid, namespace, external):
        try:
            db.identity_bindings.update_one(slot, {'$setOnInsert': slot}, upsert=True, session=session)
        except DuplicateKeyError:
            raise HTTPException(409, 'Account already bound. Administrator review required.') from None


def bound(uid, namespace, external, session=None):
    return all(db.identity_bindings.find_one(slot, {'_id': 1}, session=session)
               for slot in slots(uid, namespace, external))


def authenticated_uid(email):
    if is_telegram_address(email):
        raise HTTPException(401, 'Reserved account address')
    try:
        return ldap_uid(cfg.org_id, email)
    except ValueError:
        raise HTTPException(401, 'A valid account email is required') from None


def oidc_login(issuer, subject, email, session):
    uid = authenticated_uid(email)
    reserve(uid, ('oidc', issuer), subject, session)
    return uid


def directory_email(uid, session=None):
    # The canonical key uniquely identifies this org/email pair.
    person = db.people.find_one({'_id': uid, 'org': cfg.org_id, 'source': {'$in': ['gs', 'walk_in']},
                                 'expires': {'$gt': now()}},
                                {'org': 1, 'source': 1, 'email': 1}, session=session)
    return canonical_email(person) if person else None


@lru_cache(maxsize=1)
def chat_email_index(chat):
    for index in chat.users.list_indexes():
        if (not index.get('hidden') and not index.get('sparse') and 'partialFilterExpression' not in index
                and index.get('collation', {}).get('locale', 'simple') == 'simple'
                and list(index['key'].items()) in ([('email', 1)], [('email', 1), ('tenantId', 1)])):
            return index['name']
    raise RuntimeError('LibreChat users requires a visible full simple email or email/tenantId index')


def chat_account(chat, email, session=None):
    address = normalize_email(email)
    if not address:
        return None
    rows = list(chat.users.find({'email': address}, {'email': 1, 'tenantId': 1, 'banned': 1,
                                                   'disabled': 1, 'expiresAt': 1},
                                session=session, collation=Collation('simple'),
                                hint=chat_email_index(chat), limit=2))
    if (len(rows) == 1 and rows[0].get('email') == address
            and isinstance(rows[0]['_id'], ObjectId)):
        expiry = rows[0].get('expiresAt')
        if not rows[0].get('banned') and not rows[0].get('disabled') and (
                expiry is None or isinstance(expiry, datetime) and expiry > now()):
            return rows[0]
    return None


def chat_bound(uid, owner, session=None):
    return bound(uid, 'chat-owner', owner, session)
