"""Live group authorization for catalog reads and independent personal snapshots."""
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from jarvis_common.mongo import Resource as ResourceDocument

from .auth import admin, current, resource_groups
from .core import cfg, db, decrypt, digest, encrypt
from .enrollment import scope

router = APIRouter()
Kind = Literal['skill', 'agent', 'prompt_template']


class Resource(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    kind: Kind
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default='', max_length=2000)
    body: str = Field(min_length=1, max_length=200000)
    groups: list[str] = Field(min_length=1, max_length=100)
    enabled: bool

    @field_validator('name', 'body')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Empty resource')
        return value

    @field_validator('groups')
    @classmethod
    def audience(cls, groups):
        if any(not g.strip() or len(g) > 512 or g != g.strip() for g in groups):
            raise ValueError('Invalid group ID')
        return sorted(set(groups))


def missing():
    raise HTTPException(404, 'Resource unavailable')


def record(data, rid: str) -> ResourceDocument:
    return {'_id': rid, **scope(), 'groups': data.groups, 'enabled': data.enabled,
            'content': encrypt(data.model_dump(exclude={'groups', 'enabled'}))}


def display(row):
    if not row:
        missing()
    return dict(id=row['_id'], **decrypt(row['content']))


def managed(row):
    return dict(display(row), enabled=row['enabled'], groups=row['groups'])


@router.get('/admin/resources')
def catalog_admin(user=Depends(admin)):
    return [managed(row) for row in db.resource_catalog.find(scope())]


@router.post('/admin/resources')
def publish(data: Resource, user=Depends(admin)):
    row = record(data, uuid4().hex)
    db.resource_catalog.insert_one(row)
    return managed(row)


@router.put('/admin/resources/{rid}')
def revise(rid: str, data: Resource, user=Depends(admin)):
    return managed(db.resource_catalog.find_one_and_replace(
        {**scope(), '_id': rid}, record(data, rid), return_document=ReturnDocument.AFTER))


@router.delete('/admin/resources/{rid}', status_code=204)
def remove(rid: str, user=Depends(admin)):
    if not db.resource_catalog.delete_one({**scope(), '_id': rid}).deleted_count:
        missing()


def audience(groups):
    return {**scope(), 'enabled': True, 'groups': {'$in': groups}}


def personal(uid):
    return {**scope(), 'owner': uid}


def copy_id(uid, rid):
    return digest('resource-copy', cfg.org_id, cfg.oidc_issuer, uid, rid)


async def no_input(request: Request):
    if request.query_params:
        raise HTTPException(422, 'Catalog requests accept no parameters')
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(422, 'Catalog requests accept no body')


@router.get('/resources', dependencies=[Depends(no_input)])
def catalog(access=Depends(resource_groups)):
    uid, groups = access
    owned = set(db.resource_copies.distinct('_id', personal(uid)))
    results = []
    for row in db.resource_catalog.find(audience(groups), {'content': 1}):
        info = display(row)
        info.pop('body')
        results.append(dict(info, copied=copy_id(uid, row['_id']) in owned))
    return results


@router.get('/resources/{rid}', dependencies=[Depends(no_input)])
def detail(rid: str, access=Depends(resource_groups)):
    uid, groups = access
    row = db.resource_catalog.find_one({**audience(groups), '_id': rid})
    result = display(row)
    result['copied'] = bool(db.resource_copies.find_one(
        {**personal(uid), '_id': copy_id(uid, rid)}, {'_id': 1}))
    return result


@router.post('/resources/{rid}/pull', dependencies=[Depends(no_input)])
def pull(rid: str, access=Depends(resource_groups)):
    uid, groups = access
    # Authorize even a duplicate pull against the current source audience.
    source = db.resource_catalog.find_one({**audience(groups), '_id': rid}, {'content': 1})
    if not source:
        missing()
    key = {**personal(uid), '_id': copy_id(uid, rid)}
    try:
        row = db.resource_copies.find_one_and_update(key, {'$setOnInsert': {
            'content': encrypt(decrypt(source['content']))}}, upsert=True,
            return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        row = db.resource_copies.find_one(key)
    return display(row)


@router.get('/copies')
def copies(user=Depends(current)):
    return [display(row) for row in db.resource_copies.find(personal(user['id']))]


@router.get('/copies/{rid}')
def copy_detail(rid: str, user=Depends(current)):
    return display(db.resource_copies.find_one({**personal(user['id']), '_id': rid}))
