"""Live resource authorization, native skills and non-skill snapshots."""
from collections import Counter
from datetime import timedelta
import re
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from jarvis_common.mongo import Resource as ResourceDocument

from . import native_skills as native
from .auth import admin, current, resource_groups
from .core import cfg, db, decrypt, digest, encrypt, events, mongo, now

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
    group_id: str | None = Field(min_length=1, max_length=512)
    mode: Literal['pull', 'push', 'option', 'always'] = 'pull'
    onboarding_message: str

    @model_validator(mode='after')
    def validate_group(self):
        if self.group_id is not None and self.group_id != self.group_id.strip():
            raise ValueError('Invalid group ID')
        if self.mode == 'option' and not self.onboarding_message.strip():
            raise ValueError('Highlight in onboarding requires an onboarding message')
        return self


class Skill(ResourceFields):
    kind: Literal['skill']
    native_name: str | None = Field(default=None, max_length=64, pattern=r'^[a-z0-9]+(-[a-z0-9]+)*$')
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default='', max_length=1024)
    body: str = Field(min_length=1, max_length=100000)
    groups: list[SkillGroup] = Field(min_length=1, max_length=100)

    @model_validator(mode='after')
    def native_limits(self):
        if 'native_name' in self.model_fields_set and self.native_name is None:
            raise ValueError('Supply a native skill name or omit native_name')
        if not native.valid(native.fields(rendered(self.model_dump()))):
            raise ValueError('Invalid LibreChat name, length after URL expansion or inline always-apply setting')
        return self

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
    content = data.model_dump(exclude={'groups', 'enabled'}, exclude_none=True)
    if isinstance(data, Skill):
        content['skill_groups'] = [group.model_dump() for group in data.groups]
        return {'_id': rid, **scope(), 'kind': data.kind, 'groups': [g.group_id for g in data.groups],
                'content': encrypt(content)}
    return {'_id': rid, **scope(), 'kind': data.kind, 'groups': data.groups,
            'enabled': data.enabled, 'content': encrypt(content)}


def public_content(content):
    result = {key: content[key] for key in ('kind', 'name', 'description', 'body')}
    if 'native_name' in content:
        result['native_name'] = content['native_name']
    return result


ROOT_LINK = re.compile(r'(\[[^\]\r\n]+\]\()(/(?!/)[^\s<>()\\]*)\)')


def origin():
    parts = urlsplit(cfg.public_url)
    return parts.scheme + '://' + parts.netloc


def links(text):
    return ROOT_LINK.sub(lambda match: match[1] + origin() + match[2] + ')', text)


def rendered(info):
    if info['kind'] == 'skill':
        return dict(info, description=links(info['description']), body=links(info['body']))
    return info


def display(row):
    if not row:
        missing()
    return rendered(dict(id=row['_id'], **public_content(decrypt(row['content']))))


def skill_rules(content):
    """Read stored rules without making a disabled legacy Default row public."""
    for rule in content.get('skill_groups', []):
        if 'mode' in rule:
            if rule['mode'] in ('pull', 'push', 'option', 'always'):
                yield rule
            continue
        shown = rule.get('show_in_onboarding') is True
        if rule['group_id'] is None and not shown:
            continue
        mode = 'option' if shown else 'pull'
        if rule.get('assign_on_onboarding') is True:
            mode = 'push'
        yield dict(group_id=rule['group_id'], mode=mode, onboarding_message=rule.get('onboarding_message', ''))


def managed(row):
    if not row:
        missing()
    content = decrypt(row['content'])
    result = dict(id=row['_id'], **public_content(content))
    if content['kind'] == 'skill':
        return dict(result, groups=list(skill_rules(content)))
    return dict(result, enabled=row['enabled'], groups=row['groups'])


def skill_priorities(uid, session=None):
    person = db.people.find_one({'_id': uid, 'org': cfg.org_id, 'source': {'$in': ['gs', 'walk_in', 'telegram']},
                                 'expires': {'$gt': now()}}, {'source': 1, 'groups': 1}, session=session)
    enrollment = db.enrollments.find_one({'org': cfg.org_id, '_id': uid}, {'default_walk_in': 1}, session=session)
    if not person or not enrollment:
        return {}, False
    groups = set(decrypt(person['groups'])) if person['source'] == 'gs' and person.get('groups') else set()
    groups.discard(None)
    priorities = group_priorities(groups | {None}, session)
    # Only the existing Default walk-in audience gets a Default pull rule.
    default_pull = enrollment.get('default_walk_in') is True and set(priorities) == {None}
    priorities.setdefault(None, float('inf'))
    return priorities, default_pull


def eligible_rules(content, priorities, default_pull):
    for rule in skill_rules(content):
        group = rule['group_id']
        if group in priorities and (group is not None or rule['mode'] != 'pull' or default_pull):
            yield rule


def winning_rule(content, priorities, default_pull):
    return min(eligible_rules(content, priorities, default_pull),
               key=lambda rule: priorities[rule['group_id']], default=None)


def onboarding_skills(uid, session, *, assign=True, installed=None):
    """Choose one action per skill by ascending cohort priority."""
    priorities, default_pull = skill_priorities(uid, session)
    if not priorities:
        return []

    query = {**scope(), 'kind': 'skill', 'groups': {'$in': list(priorities)}}
    selected, pushes = [], []
    for row in db.resource_catalog.find(query, {'content': 1}, session=session):
        content = decrypt(row['content'])
        winner = winning_rule(content, priorities, default_pull)
        if not winner or winner['mode'] == 'pull':
            continue
        if assign:
            pushes.append(row['_id'])
        if winner['mode'] == 'option' and (installed is None or native.canonical(content) in installed):
            selected.append((priorities[winner['group_id']],
                             dict(name=content['name'], message=winner['onboarding_message'].strip())))
    if assign and pushes:
        db.enrollments.update_one({'_id': uid, 'org': cfg.org_id}, {
            '$addToSet': {'pending_skills': {'$each': pushes}},
            '$set': {'skills_due': now(), 'skills_revision': uuid4().hex}}, session=session)
    return [skill for _, skill in sorted(selected, key=lambda item: item[0])]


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


def default_contents(uid, session=None, rid=None):
    priorities, default_pull = skill_priorities(uid, session)
    if not priorities:
        return
    query = {**scope(), 'kind': 'skill', 'groups': {'$elemMatch': {'$type': 'null'}}}
    if rid is not None:
        query['_id'] = rid
    for row in db.resource_catalog.find(query, {'content': 1}, session=session):
        content = decrypt(row['content'])
        if any(rule['group_id'] is None for rule in eligible_rules(content, priorities, default_pull)):
            yield row['_id'], content


def default_skills(uid, session=None):
    for rid, content in default_contents(uid, session):
        yield dict(id=rid, **public_content(content))


def audience(groups):
    return {**scope(), 'groups': {'$in': groups}, '$or': [{'kind': 'skill'}, {'enabled': True}]}


def authorized_content(uid, groups, rid):
    row = db.resource_catalog.find_one({**audience(groups), '_id': rid}, {'content': 1})
    if row:
        content = decrypt(row['content'])
        return content if content['kind'] == 'skill' else public_content(content)
    for _, content in default_contents(uid, rid=rid):
        return content
    missing()


def manual_always(uid, groups, content):
    # Use fresh catalog membership for real groups, and the enrolled
    # user's Default audience. Unconfigured real groups have no priority.
    priorities, default_pull = skill_priorities(uid)
    current_priorities = group_priorities(set(groups))
    if None in priorities:
        current_priorities[None] = priorities[None]
    rule = winning_rule(content, current_priorities, default_pull)
    return bool(rule and rule['mode'] == 'always')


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


def accessible(uid, groups):
    resources = {row['_id']: display(row) for row in db.resource_catalog.find(audience(groups), {'content': 1})}
    for info in default_skills(uid):
        resources.setdefault(info['id'], rendered(info))
    return resources


def catalog_names():
    # Include collisions outside the current view. A later group change must
    # not turn two distinct catalog entries into a silent replacement.
    return Counter(native.canonical(decrypt(row['content']))
                   for row in db.resource_catalog.find({**scope(), 'kind': 'skill'}, {'content': 1}))


def inspect_skill(info, counts, library):
    data = native.fields(info)
    name = data['name']
    info.update(native_name=name, checksum=native.checksum(data), local_checksum=None,
                copied=False, skill_status='unavailable')
    if not native.valid(data):
        return
    if counts[name] != 1:
        info['skill_status'] = 'conflict'
    elif library:
        try:
            row = library.match(name)
            if row is None:
                info['skill_status'] = 'missing'
                return
            local = native.checksum(row)
            info.update(copied=True, local_checksum=local,
                        skill_status='current' if local == info['checksum'] else 'different')
        except HTTPException as exc:
            if exc.status_code == 409:
                info['skill_status'] = 'conflict'


def listing(uid, groups, rid=None):
    rows = accessible(uid, groups)
    if rid is not None and rid not in rows:
        missing()
    selected = [rows[rid]] if rid is not None else list(rows.values())
    owned = set(db.resource_copies.distinct('_id', personal(uid)))
    library = None
    counts = {}
    if any(item['kind'] == 'skill' for item in selected):
        counts = catalog_names()
        try:
            library = native.Library(uid).load()
        except HTTPException:
            pass
    for info in selected:
        if info['kind'] == 'skill':
            inspect_skill(info, counts, library)
        else:
            info['copied'] = copy_id(uid, info['id']) in owned
        if rid is None:
            info.pop('body')
    return selected


@router.get('/resources', dependencies=[Depends(no_input)])
def catalog(access=Depends(resource_groups)):
    return listing(*access)


@router.get('/resources/{rid}', dependencies=[Depends(no_input)])
def detail(rid: str, access=Depends(resource_groups)):
    return listing(*access, rid=rid)[0]


class Pull(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    checksum: str = Field(pattern='^[0-9a-f]{64}$')
    local_checksum: str | None = Field(pattern='^[0-9a-f]{64}$')


async def pull_body(request: Request, data: Pull | None = None):
    if request.query_params or (data is None and await request.body()):
        raise HTTPException(422, 'Expected skill checksums or an empty request')
    return data


@router.post('/resources/{rid}/pull')
def pull(rid: str, request: Request, data=Depends(pull_body), access=Depends(resource_groups)):
    uid, groups = access
    source = authorized_content(uid, groups, rid)
    if source['kind'] == 'skill':
        if data is None:
            raise HTTPException(422, 'Supply catalog and local checksums')
        expected = native.fields(rendered(source))
        if data.checksum != native.checksum(expected):
            raise native.conflict()
        library = native.Library(uid).load()
        previous = library.match(expected['name'])
        local = native.checksum(previous) if previous else None
        if local != data.local_checksum or local == data.checksum:
            raise native.conflict()
        # Recheck the session, current membership and catalog after native I/O.
        current_uid, current_groups = resource_groups(request, current(request))
        if current_uid != uid:
            raise HTTPException(403, 'Account changed')
        latest = authorized_content(uid, current_groups, rid)
        if (latest['kind'] != 'skill' or native.fields(rendered(latest)) != expected
                or catalog_names()[expected['name']] != 1):
            raise native.conflict()
        return library.write(expected, previous, always=manual_always(uid, current_groups, latest))
    if data is not None:
        raise HTTPException(422, 'Only skills accept checksums')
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
    uid = user['id']
    result = [info for row in db.resource_copies.find(personal(uid))
              if (info := display(row))['kind'] != 'skill']
    try:
        library = native.Library(uid).load()
    except HTTPException:
        if result or not cfg.jibre_url:
            return result
        raise
    result.extend(native.resource(row) for entries in library.names.values()
                  for row in entries if row['author'] == library.owner)
    return result


@router.get('/copies/{rid}')
def copy_detail(rid: str, user=Depends(current)):
    uid = user['id']
    if native.ID.fullmatch(rid):
        return native.resource(native.Library(uid).detail(rid))
    info = display(db.resource_copies.find_one({**personal(uid), '_id': rid}))
    if info['kind'] == 'skill':
        missing()
    return info


def push_pending(job):
    uid = job['_id']
    key = {'_id': uid, 'org': cfg.org_id, 'skills_revision': job['skills_revision']}
    library = native.Library(uid).load()
    counts = catalog_names()
    installed = {name for name, rows in library.names.items() if len(rows) == 1 and counts[name] == 1}
    for rid in job['pending_skills']:
        if not db.enrollments.find_one({**key, 'pending_skills': rid}, {'_id': 1}):
            return
        row = db.resource_catalog.find_one({**scope(), 'kind': 'skill', '_id': rid}, {'content': 1})
        if row:
            content = decrypt(row['content'])
            priorities, default_pull = skill_priorities(uid)
            rule = winning_rule(content, priorities, default_pull)
            if rule and rule['mode'] in ('push', 'option', 'always'):
                data = native.fields(rendered(content))
                name = data['name']
                always = rule['mode'] == 'always'
                if counts[name] == 1 and native.valid(data) and (always or not library.names.get(name)):
                    try:
                        previous = library.match(name)
                        if previous is None:
                            library.write(data, always=always)
                            installed.add(name)
                        elif always:
                            library.enable_always(previous)
                    except HTTPException as exc:
                        if exc.status_code not in (409, 422):
                            raise
                        events.add(1, {'operation': 'skill_push_rejected'})
        db.enrollments.update_one(key, {'$pull': {'pending_skills': rid}})

    def finish(session):
        from .invitations import release_highlights

        done = db.enrollments.update_one({**key, 'pending_skills': []},
            {'$unset': {'pending_skills': '', 'skills_revision': '', 'skills_due': ''}}, session=session)
        if done.matched_count:
            release_highlights(uid, library.owner, installed, session)

    with mongo.start_session() as session:
        session.with_transaction(finish)


def push_loop(stop):
    # Only welcomes with highlights wait for the owner's native library.
    while not stop.is_set():
        try:
            job = db.enrollments.find_one_and_update(
                {'org': cfg.org_id, 'skills_due': {'$lte': now()}},
                {'$set': {'skills_due': now() + timedelta(minutes=2)}},
                projection={'pending_skills': 1, 'skills_revision': 1}, sort=[('skills_due', 1)])
            if job:
                push_pending(job)
                continue
        except Exception:
            events.add(1, {'operation': 'skill_push_deferred'})
        stop.wait(2)
