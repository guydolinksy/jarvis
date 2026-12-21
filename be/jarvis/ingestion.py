import hmac
import time
from datetime import timedelta
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from jarvis_common.indexes import ingestion_indexes
from jarvis_common.mongo import Receipt, Record as RecordDocument

from .core import cfg, count, db, decrypt, digest, encrypt, events, mongo, now, tracer


class Access(BaseModel):
    model_config = ConfigDict(extra='forbid')
    users: list[str] = Field(max_length=1000)
    resolved: bool


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    source_id: str = Field(min_length=1, max_length=256)
    record_id: str = Field(min_length=1, max_length=1024)
    source_version: int = Field(ge=1, le=2**63 - 1)
    operation: Literal['upsert', 'delete']
    provenance: dict
    access: Access | None = None
    content: str | None = Field(default=None, max_length=500000)

    @model_validator(mode='after')
    def validate_shape(self):
        if self.operation == 'upsert' and (self.content is None or self.access is None):
            raise ValueError('Missing content or access')
        if self.operation == 'delete' and (self.content is not None or self.access is not None):
            raise ValueError('Delete must omit content and access')
        return self


def accept(record, token):
    if record.source_id.startswith("mining:") or not any(hmac.compare_digest(token.encode(), p.token.get_secret_value().encode())
               and record.source_id in p.sources for p in cfg.producers):
        raise HTTPException(403, 'Source not granted')
    key = digest(cfg.org_id, record.source_id, record.record_id)
    version = record.source_version
    identity = digest(key, version)
    body = record.model_dump()
    fingerprint = digest(body)

    def persist(session):
        receipt = db.receipts.find_one({'_id': identity}, session=session)
        if receipt:
            if receipt['hash'] != fingerprint:
                raise HTTPException(409, 'Conflicting source version')
            count('duplicates', session)
            return {'status': 'duplicate'}
        current = db.records.find_one({'_id': key}, {'version': 1, 'purging': 1}, session=session)
        db.receipts.insert_one(Receipt(_id=identity, hash=fingerprint), session=session)
        if not current or current['version'] < version:
            # A producer can replay an older directory snapshot after removal.
            # Keep its version receipt, but never restore a removed owner's data.
            retained = record.model_dump()
            requested = record.access.users if record.access else []
            removed = {row['_id'] for row in db.user_deletions.find(
                {'_id': {'$in': requested}}, {'_id': 1}, session=session)} if requested else set()
            remaining = [uid for uid in requested if uid not in removed]
            if removed:
                if remaining:
                    retained['access']['users'] = remaining
                else:
                    retained = {}
            users = remaining if record.access and record.access.resolved else []
            # Only known identities are searchable. Never partially grant an unresolved ACL.
            if users and db.users.count_documents({'_id': {'$in': users}, 'org_id': cfg.org_id},
                                                 session=session) != len(set(users)):
                users = []
            document: RecordDocument = {
                '_id': key, 'version': version, 'org': cfg.org_id, 'users': users,
                'body': encrypt(retained), 'pending': True, 'due': now()
            }
            if current and current.get('purging'):
                document['purging'] = current['purging']
            db.records.replace_one({'_id': key}, document, upsert=True, session=session)
        count('accepted', session)
        return {'status': 'accepted'}

    with mongo.start_session() as session:
        try:
            return session.with_transaction(persist)
        except DuplicateKeyError:
            return session.with_transaction(persist)


def elastic():
    headers, auth = {}, None
    if cfg.elastic_api_key:
        headers['Authorization'] = 'ApiKey ' + cfg.elastic_api_key.get_secret_value()
    elif cfg.elastic_password:
        auth = (cfg.elastic_username, cfg.elastic_password.get_secret_value())
    return httpx.Client(base_url=cfg.elastic_url.rstrip('/') + '/jarvis-v1/',
                        headers=headers, auth=auth, timeout=15, follow_redirects=False,
                        trust_env=not cfg.elastic_url.startswith('http://'))


def index_one(client):
    lease = uuid4().hex
    row = db.records.find_one_and_update(
        {'org': cfg.org_id, 'pending': True, 'due': {'$lte': now()}},
        {'$set': {'due': now() + timedelta(seconds=60), 'lease': lease}},
        sort=[('due', 1)], return_document=ReturnDocument.AFTER)
    if not row:
        return False
    body = decrypt(row['body'])
    # A versioned empty document retains ordering even after delete tombstones would expire.
    document = {'org': digest(cfg.org_id), 'users': row['users'], 'version': row['version']}
    if row['users']:
        document.update(content=body['content'], provenance=body['provenance'],
                        source_id=body['source_id'], record_id=body['record_id'])
    params = {'version': row['version'], 'version_type': 'external_gte'}
    if row.get('purging'):
        params['refresh'] = 'wait_for'
    response = client.put('_doc/' + row['_id'], json=document, params=params)
    response.raise_for_status()
    db.records.update_one({'_id': row['_id'], 'lease': lease},
                          {'$set': {'pending': False}, '$unset': {'lease': '', 'due': '', 'purging': ''}})
    return True


def index_loop():
    ingestion_indexes(db)
    with elastic() as client:
        while True:
            try:
                if client.head('').status_code == 404:
                    properties = {k: {'type': 'keyword'} for k in
                                  ('org', 'users', 'source_id', 'record_id')}
                    properties.update(content={'type': 'text'}, version={'type': 'long'},
                                      provenance={'type': 'object', 'enabled': False})
                    client.put('', json={'mappings': {'properties': properties}}).raise_for_status()
                while True:
                    with tracer.start_as_current_span('index', record_exception=False,
                                                      set_status_on_exception=False):
                        if not index_one(client):
                            break
                        events.add(1, {'operation': 'index'})
                time.sleep(2)
            except Exception:
                events.add(1, {'operation': 'index_error'})
                print('Indexing deferred', flush=True)
                time.sleep(5)


def search(user_id, query):
    with elastic() as client:
        result = client.post('_search', json={
            'size': 50, '_source': ['version'],
            'query': {'bool': {'filter': [{'term': {'users': user_id}},
                                          {'term': {'org': digest(cfg.org_id)}}],
                               'must': [{'match': {'content': query}}]}}
        })
        if result.status_code == 404:
            return []
        hits = result.raise_for_status().json()['hits']['hits']
    from .mining import grants
    allowed = None
    results = []
    for hit in hits:
        row = db.records.find_one({'_id': hit['_id'], 'org': cfg.org_id,
                                   'users': user_id, 'version': hit['_source']['version']})
        if row:
            body = decrypt(row['body'])
            if body['source_id'].startswith('mining:'):
                if allowed is None:
                    allowed = {f'mining:{platform}:{user_id}' for platform in grants(user_id)}
                if body['source_id'] not in allowed:
                    continue
            results.append({k: body[k] for k in ('source_id', 'record_id', 'content', 'provenance')})
    count('searches')
    return results
