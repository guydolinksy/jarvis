"""Serialize token rotation, Inbox pages and sends for one delegated mailbox."""
from datetime import timedelta
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pymongo import ReturnDocument

from jarvis import intervals
from jarvis.adapters import graph
from jarvis.core import cfg, db, decrypt, encrypt, events, now
from jarvis.graph_accounts import permitted, principal, profile, site
from jarvis.ingestion import Record, persist_record
from jarvis.retention import tick

LEASE = timedelta(minutes=3)


def save(owner, **values):
    if not db.scrapers.update_one(owner, {'$set': values}).matched_count:
        raise RuntimeError('Lease lost')


def acquire(query, sending=False):
    lease = uuid4().hex
    if sending:
        available = {'allow_send': True, '$or': [{'due': {'$lte': now()}}, {'lease': None}]}
    else:
        available = intervals.due('graph')
    state = db.scrapers.find_one_and_update(
        {**query, **available, 'org': cfg.org_id, 'blocked': {'$exists': False}},
        {'$set': {'lease': lease, 'due': now() + LEASE}, '$unset': {'next_sync_from': ''}},
        return_document=ReturnDocument.BEFORE)
    if not state:
        return None, None
    return state, {'_id': state['_id'], 'binding': state['binding'], 'lease': lease}


def access(client, state, owner, sending=False):
    if not permitted(state):
        raise HTTPException(403, 'Mailbox unavailable')
    app = decrypt(site(state['config_id'])['settings'])
    auth = graph.token(client, app, sending, grant_type='refresh_token', refresh_token=decrypt(state['refresh']))
    if auth.get('refresh_token'):
        save(owner, refresh=encrypt(auth['refresh_token']))
    token = auth['access_token']
    if profile(client, app, token) != (state['account'], decrypt(state['mailbox'])):
        raise ValueError('Mailbox changed')
    current = db.scrapers.find_one({**owner, 'due': {'$gt': now()}})
    if not permitted(current) or (sending and not current['allow_send']):
        raise HTTPException(403, 'Mailbox unavailable')
    return token


def page(client, state, owner):
    link = decrypt(state['checkpoint']) if state.get('checkpoint') else graph.FIRST
    if state['service'] and 'inbox_start' not in state:
        state['inbox_start'] = now()
        save(owner, inbox_start=state['inbox_start'])
    token = access(client, state, owner)
    data = graph.delta(client, link, token)
    version = round(tick().timestamp() * 1000) * 1000
    for msg in data['value']:
        if state['service']:
            from .service import receive
            save(owner, due=now() + LEASE)
            receive(client, token, state, owner, msg)
        version += 1
        row = dict(source_id=state['source_id'], record_id=msg['id'], source_version=version,
                   operation='delete' if '@removed' in msg else 'upsert',
                   provenance={'provider': 'graph', 'folder': 'inbox', 'from': msg.get('from'),
                               'received': msg.get('receivedDateTime'),
                               'url': msg.get('webLink'), 'updated': msg.get('lastModifiedDateTime')})
        if row['operation'] == 'upsert':
            body = msg.get('body') or {}
            preview = not isinstance(body.get('content'), str) or (
                not body['content'] and bool(msg.get('bodyPreview')))
            text = (msg.get('bodyPreview') or '') if preview else body['content']
            content = (msg.get('subject') or '') + '\n' + text
            row['provenance'].update(graph_preview=preview, truncated=len(content) > 500000)
            row.update(content=content[:500000], access={'users': [principal(state)], 'resolved': True})
        save(owner, due=now() + LEASE)
        result = persist_record(Record.model_validate(row), graph_binding=state['binding'],
                                graph_lease=owner['lease'])
        if result['status'] not in ('accepted', 'duplicate'):
            raise RuntimeError('No acknowledgment')
    more = '@odata.nextLink' in data
    continuation = graph.delta_url(data.get('@odata.nextLink') or data['@odata.deltaLink'])
    stamp = now()
    values = dict(checkpoint=encrypt(continuation), ready=not more, lease=None, due=stamp)
    if not more:
        seconds = intervals.sync_seconds('graph', state['config_id'])
        values.update(next_sync_from=stamp, due=stamp + timedelta(seconds=seconds))
    save(owner, **values)
    events.add(1, {'operation': 'scrape_page'})


def sync(client, key):
    state, owner = acquire({'_id': key})
    if not state:
        return
    try:
        intervals.sync_seconds('graph', state.get('config_id'))
        page(client, state, owner)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 410:
            # Retire the stale grant generation before a clean delta baseline.
            save(owner, binding=uuid4().hex, checkpoint=None, ready=False, due=now(), lease=None)
        elif status in (400, 401, 403, 404):
            save(owner, blocked=status, due=None, lease=None)
        else:
            raise
    except ValueError:
        save(owner, blocked=422, due=None, lease=None)
