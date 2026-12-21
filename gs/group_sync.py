"""Publish one complete directory observation in a MongoDB transaction."""
from datetime import UTC, datetime, timedelta
from typing import cast

from cryptography.fernet import Fernet
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings
from pymongo import MongoClient, UpdateOne
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from jarvis_common.codec import digest, encrypt
from jarvis_common.mongo import JarvisDatabase, Person


class Settings(BaseSettings):
    mongo_url: SecretStr = Field(min_length=1)
    encryption_key: SecretStr
    org_id: str = Field(default='default', pattern=r'\S')
    oidc_issuer: str = Field(pattern=r'^https?://[^/\s]+')
    gs_ttl: int = Field(default=900, ge=60)


class Member(BaseModel):
    subject: str = Field(min_length=1, max_length=2048)
    name: str = Field(min_length=1, max_length=1024)
    email: str | None
    groups: set[str] = Field(min_length=1)


def synchronize(cfg, scan):
    cipher = Fernet(cfg.encryption_key.get_secret_value().encode())
    scope = {'org': cfg.org_id, 'issuer': cfg.oidc_issuer.rstrip('/')}

    def plan(session=None):
        rows = db.groups.find(scope, {'group_id': 1, 'enabled': 1, 'priority': 1}, session=session)
        return sorted((row.get('priority', 100), row['group_id']) for row in rows if row['enabled'])

    def publish(session):
        if plan(session) != expected:
            raise ValueError('Group configuration changed during sync')
        instant = datetime.now(UTC)
        expiry = instant + timedelta(seconds=cfg.gs_ttl)
        prior = {p['_id']: p for p in db.people.find(
            {**scope, 'source': 'gs'}, {'expires': 1}, session=session)}
        # Re-read on every transaction retry. Both pending and completed
        # deletions block publication, even when the LDAP scan predates deletion.
        blocked = {row['_id'] for row in db.user_deletions.find(
            scope, {'_id': 1}, session=session)}
        updates = []
        removed = prior.keys() - people.keys() - blocked
        revoke = set(removed)
        for uid, member in people.items():
            if uid in blocked:
                continue
            old = prior.get(uid)
            if not old or old['expires'] <= instant:
                revoke.add(uid)
            record = Person(
                _id=uid, org=scope['org'], issuer=scope['issuer'], source='gs', expires=expiry,
                subject=encrypt(cipher, member.subject), label=encrypt(cipher, member.name),
                groups=encrypt(cipher, sorted(member.groups)),
                email=encrypt(cipher, member.email) if member.email else None,
            )
            fields = {key: value for key, value in record.items() if key != '_id'}
            # Retire legacy GS mappings without reading or resolving platform IDs.
            updates.append(UpdateOne({'_id': uid, **scope},
                                     {'$set': fields, '$unset': {'ims': '', 'since': ''}}, upsert=True))

        if removed:
            db.people.update_many({**scope, 'source': 'gs', '_id': {'$in': list(removed)}},
                                  {'$set': {'expires': instant, 'groups': encrypt(cipher, []), 'email': None},
                                   '$unset': {'ims': '', 'since': ''}}, session=session)
        if revoke:
            db.onboarding.update_many({**scope, '_id': {'$in': list(revoke)},
                                       'verified_until': {'$gt': instant}},
                                      {'$set': {'verified_until': instant}}, session=session)
        if updates:
            db.people.bulk_write(updates, session=session)
        return len(updates)

    with MongoClient(cfg.mongo_url.get_secret_value(), tz_aware=True,
                     serverSelectionTimeoutMS=8000) as mongo:
        db = cast(JarvisDatabase, mongo['jarvis'])
        expected = plan()
        groups = [group for _, group in expected]
        allowed = set(groups)
        people = {}
        for member in scan(groups):
            uid = digest(scope['org'], scope['issuer'], member.subject)
            if uid in people or not member.groups <= allowed:
                raise ValueError('Duplicate subject or unexpected group')
            people[uid] = member
        with mongo.start_session() as session:
            return session.with_transaction(
                publish, read_concern=ReadConcern('snapshot'), write_concern=WriteConcern('majority'))
