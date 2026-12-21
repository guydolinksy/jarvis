"""Live group authorization for catalog reads and independent personal snapshots."""
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from jarvis_common.mongo import Resource as ResourceDocument

from .auth import admin, current, resource_groups
from .core import cfg, db, decrypt, digest, encrypt, now

router = APIRouter()


def scope():
    return {'org': cfg.org_id, 'issuer': cfg.oidc_issuer}


class ResourceFields(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default='', max_length=2000)
    body: str = Field(min_length=1, max_length=200000)

    @field_validator('name', 'body')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Empty resource')
        return value


class SkillGroup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    group_id: str = Field(min_length=1, max_length=512)
    show_in_onboarding: bool
    onboarding_message: str

    @model_validator(mode='after')
    def validate_group(self):
        if self.group_id != self.group_id.strip():
            raise ValueError('Invalid group ID')
        if self.show_in_onboarding and not self.onboarding_message.strip():
            raise ValueError('Supply a message for each group shown in onboarding')
        return self


class Skill(ResourceFields):
    kind: Literal['skill']
    groups: list[SkillGroup] = Field(min_length=1, max_length=100)

    @field_validator('groups')
    @classmethod
    def unique_groups(cls, groups):
        if len({group.group_id for group in groups}) != len(groups):
            raise ValueError('Duplicate skill group')
        return groups


class Publication(ResourceFields):
    kind: Literal['agent', 'prompt_template']
    groups: list[str] = Field(min_length=1, max_length=100)
    enabled: bool

    @field_validator('groups')
    @classmethod
    def audience(cls, groups):
        if any(not g.strip() or len(g) > 512 or g != g.strip() for g in groups):
            raise ValueError('Invalid group ID')
        return sorted(set(groups))


Resource = Skill | Publication


def missing():
    raise HTTPException(404, 'Resource unavailable')


def group_priorities(groups, session=None):
    priorities = {}
    selector = {'org': cfg.org_id, 'group_ids': {'$in': list(groups)}}
    for cohort in db.cohorts.find(selector, {'priority': 1, 'group_ids': 1}, session=session):
        for group in groups.intersection(cohort['group_ids']):
            if group not in priorities or cohort['priority'] < priorities[group]:
                priorities[group] = cohort['priority']
    return priorities


def record(data, rid: str) -> ResourceDocument:
    content = data.model_dump(exclude={'groups', 'enabled'})
    if isinstance(data, Skill):
        content['skill_groups'] = [group.model_dump() for group in data.groups]
        return {'_id': rid, **scope(), 'kind': data.kind, 'groups': [g.group_id for g in data.groups],
                'content': encrypt(content)}
    return {'_id': rid, **scope(), 'kind': data.kind, 'groups': data.groups,
            'enabled': data.enabled, 'content': encrypt(content)}


def public_content(content):
    return {key: content[key] for key in ('kind', 'name', 'description', 'body')}


def display(row):
    if not row:
        missing()
    return dict(id=row['_id'], **public_content(decrypt(row['content'])))


def managed(row):
    if not row:
        missing()
    content = decrypt(row['content'])
    result = dict(id=row['_id'], **public_content(content))
    if content['kind'] == 'skill':
        return dict(result, groups=content['skill_groups'])
    return dict(result, enabled=row['enabled'], groups=row['groups'])


def invitation_skills(uid, session):
    person = db.people.find_one({'_id': uid, 'org': cfg.org_id, 'source': 'gs',
                                 'expires': {'$gt': now()}}, {'groups': 1}, session=session)
    if not person or not person.get('groups'):
        return
    groups = {group for group in decrypt(person['groups']) if group is not None}
    if not groups:
        return
    # Saved rules stay dormant until a concrete cohort supplies a priority.
    priorities = group_priorities(groups, session)
    if not priorities:
        return

    query = {**scope(), 'kind': 'skill', 'groups': {'$in': list(priorities)}}
    selected = []
    for row in db.resource_catalog.find(query, {'content': 1}, session=session):
        content = decrypt(row['content'])
        eligible = ((priorities[rule['group_id']], rule['onboarding_message'].strip())
                    for rule in content['skill_groups']
                    if rule['group_id'] in priorities and rule['show_in_onboarding'])
        winner = min(eligible, key=lambda item: item[0], default=None)
        if winner:
            priority, message = winner
            selected.append((priority, dict(name=content['name'], message=message)))
    for _, skill in sorted(selected, key=lambda item: item[0]):
        yield skill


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
    return {**scope(), 'groups': {'$in': groups}, '$or': [{'kind': 'skill'}, {'enabled': True}]}


def authorized_content(groups, rid):
    row = db.resource_catalog.find_one({**audience(groups), '_id': rid}, {'content': 1})
    if not row:
        missing()
    return public_content(decrypt(row['content']))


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
    result = dict(id=rid, **authorized_content(groups, rid))
    result['copied'] = bool(db.resource_copies.find_one(
        {**personal(uid), '_id': copy_id(uid, rid)}, {'_id': 1}))
    return result


@router.post('/resources/{rid}/pull', dependencies=[Depends(no_input)])
def pull(rid: str, access=Depends(resource_groups)):
    uid, groups = access
    # Authorize even a duplicate pull against the current source audience.
    source = authorized_content(groups, rid)
    key = {**personal(uid), '_id': copy_id(uid, rid)}
    try:
        row = db.resource_copies.find_one_and_update(key, {'$setOnInsert': {
            'content': encrypt(source)}}, upsert=True,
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
