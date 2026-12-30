"""Versioned import publication. Elasticsearch holds the intent and RustFS the encrypted original."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from functools import lru_cache
import json
import re
import ssl
from uuid import uuid4

from botocore.exceptions import ClientError
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
import httpx
from pymongo.errors import PyMongoError

from . import storage
from .core import cfg, db, decrypt, digest, encrypt, now
from .retention import iso, tick
# Public in-process entry points used by the paired-device connector.
from .skills.alfred_artifacts.scripts.artifacts import get_artifact as get_artifact, put_artifact as put_artifact

ORG = digest(cfg.org_id)
PREFIX = f'imports-v2/{ORG}/'
INDEX = 'jarvis-imports-v2'
KEY = re.compile(r'(?:[0-9a-f]{64}|alfred-[0-9a-f]{32})')
MAPPING = {name: {'type': 'keyword'} for name in
           ('org', 'users', 'cleanup_users', 'key', 'state', 'source_id', 'record_id', 'object_key', 'fingerprint')}
MAPPING.update(content={'type': 'text'}, version={'type': 'long'}, provenance={'type': 'object', 'enabled': False},
               scope={'type': 'object', 'enabled': False}, garbage={'type': 'keyword'},
               started={'type': 'date'}, stored_at={'type': 'date'}, expires_at={'type': 'date'})


def unavailable():
    return HTTPException(503, 'Import storage unavailable. Keep the previous checkpoint.')


@lru_cache(maxsize=1)
def elastic_tls():
    context = ssl.create_default_context()
    if cfg.elastic_ca_certs:
        context.load_verify_locations(cafile=cfg.elastic_ca_certs)
    return context


def elastic():
    if not cfg.elastic_url:
        raise unavailable()
    headers, auth = {}, None
    if cfg.elastic_api_key:
        headers['Authorization'] = 'ApiKey ' + cfg.elastic_api_key.get_secret_value()
    elif cfg.elastic_password:
        auth = (cfg.elastic_username, cfg.elastic_password.get_secret_value())
    return httpx.Client(base_url=cfg.elastic_url.rstrip('/') + '/' + INDEX + '/', headers=headers, auth=auth,
                        verify=elastic_tls(), timeout=20, follow_redirects=False, trust_env=False)


@contextmanager
def resources():
    try:
        with elastic() as es, storage.store(PREFIX) as s3:
            # Prevent writes from auto-creating an index with dynamic ACL fields.
            es.head('').raise_for_status()
            yield es, s3
    except (httpx.HTTPError, PyMongoError, InvalidToken, ValueError, TypeError, KeyError, OSError):
        raise unavailable() from None


def current(es, key):
    if not KEY.fullmatch(key):
        raise unavailable()
    response = es.get('_doc/' + key)
    if response.status_code == 404 and response.json().get('found') is False:
        return None
    entry = response.raise_for_status().json()
    doc = entry['_source']
    if doc.get('org') != ORG or doc.get('key') != key:
        raise unavailable()
    return entry


def replace(es, old, doc):
    params = ({'if_seq_no': old['_seq_no'], 'if_primary_term': old['_primary_term']} if old
              else {'op_type': 'create'})
    response = es.put('_doc/' + doc['key'], params=params, json=doc)
    if response.status_code == 409:
        return False
    response.raise_for_status()
    return True


def refresh(es):
    if es.post('_refresh').raise_for_status().json()['_shards']['failed']:
        raise unavailable()


def hits(es, filters, *, sort=None, after=None, fields=False, size=100, query=None):
    sort = sort or [{'key': 'asc'}]
    while True:
        request = {'size': size, 'sort': sort, '_source': fields, 'track_total_hits': False,
                   'query': {'bool': {'filter': [{'term': {'org': ORG}}, *filters]}}}
        if query:
            request['query']['bool']['must'] = [{'match': {'content': query}}]
        if after:
            request['search_after'] = after
        page = es.post('_search', json=request).raise_for_status().json()
        if page.get('timed_out') or page['_shards']['failed']:
            raise unavailable()
        entries = page['hits']['hits']
        yield from entries
        if len(entries) < size:
            return
        after = entries[-1]['sort']


def validate_object(key, path):
    if not KEY.fullmatch(key) or not re.fullmatch(re.escape(PREFIX + key + '/') + '[0-9a-f]{32}', path):
        raise unavailable()


def original(s3, doc):
    path = doc['object_key']
    validate_object(doc['key'], path)
    try:
        response = s3.get_object(Bucket=cfg.jarvis_s3_bucket, Key=path)
    except ClientError as exc:
        if exc.response['Error']['Code'] == 'NoSuchKey':
            return None
        if exc.response['ResponseMetadata']['HTTPStatusCode'] == 403:
            # A prefix-limited ListBucket policy may hide absence from GET.
            page = s3.list_objects_v2(Bucket=cfg.jarvis_s3_bucket, Prefix=path, MaxKeys=1)
            if not page.get('Contents') and page.get('IsTruncated') is False:
                return None
        raise
    with closing(response['Body']) as stream:
        sealed = stream.read()
    envelope = decrypt(sealed)
    if (not all(digest(path, uid) in envelope['allowed'] for uid in doc['users'])
            or envelope['object_key'] != path or envelope['fingerprint'] != doc['fingerprint']
            or response['Metadata'].get('expires_at') != envelope['expires_at']
            or envelope['body']['source_id'] != doc['source_id']
            or envelope['body']['source_version'] != doc['version']
            or envelope['scope'] != doc['scope']):
        raise unavailable()
    if doc['state'] == 'ready' and any(doc[k] != envelope[k] for k in ('stored_at', 'expires_at')):
        raise unavailable()
    return envelope


def live(doc):
    return doc['state'] == 'ready' and datetime.fromisoformat(doc['expires_at']) > now()


def cleanup(stores, entry):
    es, s3 = stores
    doc = entry['_source']
    for path in doc.get('garbage', []):
        validate_object(doc['key'], path)
        s3.delete_object(Bucket=cfg.jarvis_s3_bucket, Key=path)
    if doc.get('garbage'):
        replace(es, entry, {k: v for k, v in doc.items() if k not in ('garbage', 'cleanup_users')})


def marker(doc):
    # A minimal ordering fence prevents replay without retaining any source content or ACL.
    result = {k: doc[k] for k in ('org', 'key', 'version', 'fingerprint')}
    if identity := doc.get('scope', {}).get('file_identity'):
        result['scope'] = {'file_identity': identity}
    garbage = doc.get('garbage', []) + ([doc['object_key']] if doc.get('object_key') else [])
    if garbage:
        result['cleanup_users'] = sorted(set(doc.get('cleanup_users', []) + doc['users']))
    return dict(result, users=[], state='retired', garbage=garbage)


def finalize(es, entry, envelope):
    doc = entry['_source']
    if datetime.fromisoformat(envelope['expires_at']) <= now():
        return replace(es, entry, marker(doc))
    body = envelope['body']
    return replace(es, entry, dict(doc, state='ready', stored_at=envelope['stored_at'],
                                   expires_at=envelope['expires_at'], content=body['content'],
                                   record_id=body['record_id'], provenance=body['provenance']))


def write(stores, key, body, users, *, scope=None, check=None, automatic=False):
    """Reserve first, then upload one immutable object and publish by compare-and-set."""
    es, s3 = stores
    version = body['source_version']
    fingerprint = digest({k: v for k, v in body.items() if k != 'source_version'} if automatic else body)
    source = body['source_id']
    started = False
    for _ in range(10):
        entry = current(es, key)
        old = entry['_source'] if entry else {}
        # Check the full path identity on every CAS attempt, even for retired
        # versions. A transcript can supply the same public ID as a file.
        if old and old.get('scope', {}).get('file_identity') != (scope or {}).get('file_identity'):
            raise HTTPException(409, 'Conflicting artifact identity')
        if old and old['version'] > version:
            if old['state'] in ('pending', 'retry'):
                raise unavailable()
            return 'duplicate'
        same = old.get('fingerprint') == fingerprint
        if old.get('version') == version and not same:
            raise HTTPException(409, 'Conflicting source version')
        if same and (automatic or old['version'] == version):
            if old['state'] in ('ready', 'retired'):
                if old.get('garbage'):
                    cleanup(stores, entry)
                if old['state'] == 'ready' and live(old) and original(s3, old) is None:
                    raise unavailable()
                if check:
                    check()
                return 'accepted' if started else 'duplicate'
            if old['state'] == 'pending':
                if not set(old['users']).issubset(users) or old['scope'] != (scope or {}):
                    raise HTTPException(409, 'Import grant changed')
                if check:
                    check()
                envelope = original(s3, old)
                if envelope is None:
                    # A feed cutoff taken before this tick cannot include this upload.
                    stamp = tick()
                    expires = iso(stamp + timedelta(days=cfg.jarvis_record_retention_days))
                    payload = {k: v for k, v in body.items() if k != 'access'}
                    payload['source_version'] = old['version']
                    envelope = dict(object_key=old['object_key'], fingerprint=fingerprint,
                                    stored_at=iso(stamp), expires_at=expires, body=payload,
                                    scope=old['scope'], allowed=[digest(old['object_key'], uid) for uid in old['users']])
                    try:
                        s3.put_object(Bucket=cfg.jarvis_s3_bucket, Key=old['object_key'],
                                      Body=encrypt(envelope), Metadata={'expires_at': expires}, IfNoneMatch='*')
                    except ClientError as exc:
                        if exc.response['ResponseMetadata']['HTTPStatusCode'] in (409, 412):
                            continue
                        raise
                latest = current(es, key)
                if latest and latest['_source'].get('object_key') != old['object_key']:
                    # A revoke or newer revision won while this object was in flight.
                    s3.delete_object(Bucket=cfg.jarvis_s3_bucket, Key=old['object_key'])
                    continue
                if check:
                    check()
                finalize(es, entry, envelope)
                started = True
                continue
        if check:
            check()
        doc = dict(org=ORG, key=key, version=version, fingerprint=fingerprint, users=sorted(set(users)),
                   scope=scope or {}, state='pending', started=iso(now()), source_id=source,
                   object_key=PREFIX + key + '/' + uuid4().hex,
                   garbage=marker(old)['garbage'] if old else [])
        if old and doc['garbage']:
            doc['cleanup_users'] = sorted(set(old['users'] + old.get('cleanup_users', [])))
        if not users or body['operation'] == 'delete':
            doc.pop('object_key')
            doc = marker(doc)
        if replace(es, entry, doc):
            started = True
    raise unavailable()


def authorized(stores, entry, access):
    """Check the realtime generation again after fetching the bound private object."""
    es, s3 = stores
    doc = entry['_source']
    if access.uid not in doc['users'] or not live(doc) or access.uid not in valid_users(doc):
        return None
    envelope = original(s3, doc)
    if envelope is None:
        raise unavailable()
    body = envelope['body']
    body['access'] = dict(users=doc['users'], resolved=True)
    row = dict(_id=doc['key'], org=cfg.org_id, version=doc['version'], users=doc['users'])
    source = access.source(row, body)
    if not source:
        return None
    latest = current(es, doc['key'])
    if (not latest or latest['_seq_no'] != entry['_seq_no'] or not live(doc)
            or access.uid not in valid_users(doc)):
        raise unavailable()
    return source, body


def valid_users(doc):
    """Only definitive revocations justify cleanup. Temporary auth expiry never does."""
    from .record_access import import_binding
    scope = doc['scope']
    platform = scope['platform']
    users = doc['users']
    if platform in ('producer', 'graph'):
        if platform == 'graph':
            from .graph_accounts import graph_grant, principal
            grant = graph_grant(doc['source_id'], scope['binding'])
            # An older unscoped scraper row grants no reads. Leave its originals to normal expiry.
            if not grant and db.scrapers.find_one({'_id': digest(cfg.org_id, doc['source_id']),
                                                   'binding': scope['binding'], 'org': {'$exists': False}}, {'_id': 1}):
                return users
            if not grant or users != [principal(grant)]:
                return []
            if grant['service']:
                return users
        return sorted(db.users.distinct('_id', {'org_id': cfg.org_id, '_id': {'$in': users},
                                                 'profile': {'$exists': True}}))
    if len(users) != 1:
        return []
    uid = users[0]
    query = {'org': cfg.org_id, 'uid': uid}
    if platform == 'alfred':
        grant = db.alfred_devices.find_one({**query, '_id': scope['device'], 'created_at': {'$exists': True},
                                           'expires': {'$exists': False}}, {'_id': 1})
    elif platform in ('jabber', 'outlook'):
        grant = db.alfred.find_one({'org': cfg.org_id, '_id': scope['grant'], 'grant_epoch': scope['epoch']},
                                   {'_id': 1})
    else:
        grant = db.mining.find_one({**query, '_id': scope['grant'], 'platform': platform,
                                    'grant_epoch': scope['epoch']}, {'config': 1})
        if grant:
            config = decrypt(grant['config'])
            if (import_binding(platform, config) != scope['binding']
                    or (platform != 'email' and scope.get('channel') not in config['channel_ids'])):
                return []
    return users if grant else []


def reconcile_entry(stores, key, excluding=None):
    es, s3 = stores
    for _ in range(8):
        entry = current(es, key)
        if not entry:
            return
        doc = entry['_source']
        if doc.get('garbage'):
            cleanup(stores, entry)
            continue
        if doc['state'] in ('retired', 'retry'):
            return
        if excluding is not None:
            if excluding not in doc['users']:
                return
            users = [u for u in doc['users'] if u != excluding]
        elif doc['state'] == 'ready' and not live(doc):
            db.onboarding.update_many({'org': cfg.org_id, '_id': {'$in': doc['users']}},
                                      {'$max': {'expired_records_through': datetime.fromisoformat(doc['stored_at'])}})
            users = []
        else:
            users = valid_users(doc)
        if users != doc['users']:
            replace(es, entry, dict(doc, users=users) if users else marker(doc))
            continue
        if doc['state'] == 'pending':
            envelope = original(s3, doc)
            if envelope is not None:
                finalize(es, entry, envelope)
                continue
            if datetime.fromisoformat(doc['started']) < now() - timedelta(minutes=5):
                # No object was submitted. Permit only a matching retry or a newer revision.
                replacement = marker(doc)
                replacement['state'] = 'retry'
                replace(es, entry, replacement)
                continue
        return
    raise unavailable()


def remove_owner(uid):
    with resources() as stores:
        es, _ = stores
        for _ in range(4):
            refresh(es)
            selectors = [{'bool': {'should': [{'term': {'users': uid}}, {'term': {'cleanup_users': uid}}],
                                   'minimum_should_match': 1}}]
            keys = [hit['_id'] for hit in hits(es, selectors)]
            if not keys:
                return
            for key in keys:
                reconcile_entry(stores, key, excluding=uid)
    raise unavailable()


def reconcile(*, sweep=False):
    with elastic() as es:
        if es.head('').status_code == 404:
            response = es.put('', json={'mappings': {'dynamic': 'strict', 'properties': MAPPING}})
            if response.status_code != 400 or response.json()['error']['type'] != 'resource_already_exists_exception':
                response.raise_for_status()
        if sweep:
            # A live-reload startup can have created this new strict index
            # before all writers had their cleanup fields. Never touch legacy indices.
            properties = es.get('_mapping').raise_for_status().json()[INDEX]['mappings']['properties']
            missing = {k: v for k, v in MAPPING.items() if k not in properties}
            if missing:
                es.put('_mapping', json={'properties': missing}).raise_for_status()
    with resources() as stores:
        es, s3 = stores
        # Scheduled cleanup can wait for ES's normal refresh. Interactive
        # review and synchronous deletion still explicitly refresh their view.
        due = [{'term': {'state': 'pending'}}, {'range': {'expires_at': {'lte': 'now'}}},
               {'exists': {'field': 'garbage'}}]
        if sweep:
            due.append({'term': {'state': 'ready'}})
        filters = [{'bool': {'should': due, 'minimum_should_match': 1}}]
        for hit in hits(es, filters):
            try:
                reconcile_entry(stores, hit['_id'])
            except (HTTPException, ClientError, InvalidToken, KeyError, ValueError, httpx.HTTPError):
                # One damaged object cannot prevent expiry of other owners' data.
                from .core import events
                events.add(1, {'operation': 'import_reconcile_error'})
        if not sweep:
            return
        # A superseded upload can arrive after deletion of its pending intent.
        # Object generations are random and never reused. Confirm against a
        # realtime document before touching only this organization's v2 keys.
        for page in s3.get_paginator('list_objects_v2').paginate(Bucket=cfg.jarvis_s3_bucket, Prefix=PREFIX):
            for item in page.get('Contents', []):
                path = item['Key']
                if not path.startswith(PREFIX) or item['LastModified'] > now() - timedelta(minutes=5):
                    continue
                key = path[len(PREFIX):].partition('/')[0]
                validate_object(key, path)
                entry = current(es, key)
                if entry and entry['_source'].get('object_key') != path:
                    s3.delete_object(Bucket=cfg.jarvis_s3_bucket, Key=path)


def totals():
    with elastic() as es:
        def count(state):
            filters = [{'term': {'org': ORG}}, {'term': {'state': state}}]
            if state == 'ready':
                filters.append({'range': {'expires_at': {'gt': 'now'}}})
            result = es.post('_count', json={'query': {'bool': {'filter': filters}}}).raise_for_status().json()
            if result['_shards']['failed']:
                raise unavailable()
            return result['count']

        try:
            return dict(indexed=count('ready'), pending=count('pending'))
        except (httpx.HTTPError, KeyError, ValueError):
            raise unavailable() from None
