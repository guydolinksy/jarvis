"""Publish one complete directory observation in a MongoDB transaction."""
from datetime import UTC, datetime, timedelta
from typing import cast

from cryptography.fernet import Fernet
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings
from pymongo import MongoClient, UpdateOne
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from jarvis_common.codec import digest, encrypt, is_telegram_address, ldap_uid
from jarvis_common.mongo import JarvisDatabase, Person


class Settings(BaseSettings):
    mongo_url: SecretStr = Field(min_length=1)
    encryption_key: SecretStr
    org_id: str = Field(default='default', pattern=r'\S')
    gs_ttl: int = Field(default=900, ge=60)


class Member(BaseModel):
    name: str = Field(min_length=1, max_length=1024)
    email: str
    groups: set[str]


def synchronize(cfg, scan):
    cipher = Fernet(cfg.encryption_key.get_secret_value().encode())
    organization = {'org': cfg.org_id}
    directory = {**organization, 'source': 'gs'}

    def plan(session=None):
        rows = db.cohorts.find(organization, {'group_ids': 1, 'priority': 1}, session=session)
        selections = {}
        for row in rows:
            ids = row['group_ids']
            if not isinstance(ids, list) or not ids or any(
                group is not None and (not isinstance(group, str) or not group.strip())
                for group in ids
            ):
                raise ValueError('Invalid cohort group selection')
            selections[row['_id']] = (row['priority'], tuple(ids))
        return selections

    def publish(session):
        if plan(session) != expected:
            raise ValueError('Cohort configuration changed during sync')
        instant = datetime.now(UTC)
        expiry = instant + timedelta(seconds=cfg.gs_ttl)
        catalog_updates = []
        for group_id, name in catalog.items():
            key = digest(cfg.org_id, group_id)
            catalog_updates.append(UpdateOne(
                {'_id': key, **organization},
                {'$set': {'group_id': group_id, 'name': name, 'source': 'gs',
                          'seen': instant, 'expires': expiry}}, upsert=True))
        if catalog_updates:
            db.discovered_groups.bulk_write(catalog_updates, session=session)
        db.discovered_groups.delete_many(
            {**organization, 'source': 'gs', 'group_id': {'$nin': list(catalog)}}, session=session)
        prior = {p['_id']: p for p in db.people.find(
            directory, {'expires': 1}, session=session)}
        updates = []
        removed = prior.keys() - people.keys()
        revoke = set(removed)
        for uid, member in people.items():
            old = prior.get(uid)
            if not old or old['expires'] <= instant or not member.groups:
                revoke.add(uid)
            record = Person(
                _id=uid, org=cfg.org_id, source='gs', expires=expiry,
                label=encrypt(cipher, member.name),
                groups=encrypt(cipher, sorted(member.groups)),
                email=encrypt(cipher, member.email),
            )
            fields = {key: value for key, value in record.items() if key != '_id'}
            updates.append(UpdateOne(
                {'_id': uid, **organization, 'source': {'$in': ['gs', 'walk_in']}},
                {'$set': fields, '$setOnInsert': {'discovered_at': instant}}, upsert=True))

        if removed:
            db.people.update_many({**directory, '_id': {'$in': list(removed)}},
                                  {'$set': {'expires': instant, 'groups': encrypt(cipher, []), 'email': None}}, session=session)
        if revoke:
            db.onboarding.update_many({**organization, '_id': {'$in': list(revoke)},
                                       'verified_until': {'$gt': instant}},
                                      {'$set': {'verified_until': instant}}, session=session)
        if updates:
            db.people.bulk_write(updates, session=session)
        return len(updates)

    with MongoClient(cfg.mongo_url.get_secret_value(), tz_aware=True,
                     serverSelectionTimeoutMS=8000) as mongo:
        db = cast(JarvisDatabase, mongo['jarvis'])
        expected = plan()
        allowed = {group for _, ids in expected.values() for group in ids if group is not None}
        people = {}
        catalog, members = scan(sorted(allowed))
        for member in members:
            if is_telegram_address(member.email):
                continue
            uid = ldap_uid(cfg.org_id, member.email)
            if uid in people or not member.groups <= allowed:
                raise ValueError('Duplicate email or unexpected group')
            people[uid] = member
        with mongo.start_session() as session:
            return session.with_transaction(
                publish, read_concern=ReadConcern('snapshot'), write_concern=WriteConcern('majority'))
