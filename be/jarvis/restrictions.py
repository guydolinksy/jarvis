"""Private draft outbound decisions. No connector consumes these rules."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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


class Category(Decisions):
    scope: Literal['category']
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Target(Decisions):
    platform: Literal['jabber', 'slack', 'mattermost', 'teams', 'telegram', 'email']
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


@router.put('')
def save(data: Settings, user=Depends(current)) -> Settings:
    key = {'_id': user['id'], 'org': cfg.org_id}
    rules = encrypt(data.model_dump()['rules'])

    def persist(session):
        # Serialize with synchronous deletion, even on the first save.
        if not db.users.update_one({'_id': user['id'], 'org_id': cfg.org_id},
                                   {'$inc': {'restrictions_revision': 1}}, session=session).matched_count:
            raise HTTPException(401, 'Account unavailable')
        db.restrictions.replace_one(key, dict(key, rules=rules), upsert=True, session=session)

    with mongo.start_session() as session:
        session.with_transaction(persist)
    return data
