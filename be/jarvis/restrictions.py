"""Owner restrictions evaluated by the send_message workflow."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from jarvis_common.mongo import RestrictionDecision

from .auth import current
from .core import cfg, db, decrypt, encrypt, mongo

def no_parameters(request: Request):
    if request.query_params:
        raise HTTPException(422, 'Restrictions accept no query parameters')


router = APIRouter(prefix='/settings/restrictions', dependencies=[Depends(no_parameters)])


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Decisions(Strict):
    me: RestrictionDecision
    assistant: RestrictionDecision
    trusted_private_only: bool = False


class Category(Decisions):
    scope: Literal['category']
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Target(Decisions):
    platform: Literal['jabber', 'slack', 'mattermost', 'teams', 'telegram', 'email', 'graph']
    connection: str = Field(pattern='^[0-9a-f]{32}$')


class Connection(Target):
    scope: Literal['connection']


class Channel(Target):
    scope: Literal['channel']
    channel: str = Field(min_length=1, max_length=512, pattern=r'^\S(?:[^\r\n\x00]*\S)?$')


class Settings(Strict):
    rules: list[Annotated[Category | Connection | Channel, Field(discriminator='scope')]] = Field(max_length=200)


@router.get('')
def read(user=Depends(current)) -> Settings:
    row = db.restrictions.find_one({'_id': user['id'], 'org': cfg.org_id})
    return Settings(rules=decrypt(row['rules']) if row else [])


def lock_owner(uid, session):
    # Serialize both writers with synchronous user deletion.
    if not db.users.update_one({'_id': uid, 'org_id': cfg.org_id},
                               {'$inc': {'restrictions_revision': 1}}, session=session).matched_count:
        raise HTTPException(401, 'Account unavailable')


def initialize(uid, owner, proof, args):
    from .contact import authorized

    try:
        data = Settings.model_validate(args)
    except ValidationError:
        raise HTTPException(422, 'Invalid restriction rules') from None
    key = {'_id': uid, 'org': cfg.org_id}
    rules = encrypt(data.model_dump()['rules'])

    def insert(session):
        if not authorized(uid, dict(owner=owner, proof=proof), session):
            raise HTTPException(403, 'Owner unavailable')
        if db.restrictions.find_one(key, {'_id': 1}, session=session):
            return {'created': False}
        lock_owner(uid, session)
        result = db.restrictions.update_one(key, {'$setOnInsert': {'rules': rules}}, upsert=True, session=session)
        return {'created': result.upserted_id is not None}

    with mongo.start_session() as session:
        return session.with_transaction(insert)


@router.put('')
def save(data: Settings, user=Depends(current)) -> Settings:
    key = {'_id': user['id'], 'org': cfg.org_id}
    rules = encrypt(data.model_dump()['rules'])

    def persist(session):
        lock_owner(user['id'], session)
        db.restrictions.replace_one(key, dict(key, rules=rules), upsert=True, session=session)

    with mongo.start_session() as session:
        session.with_transaction(persist)
    return data
