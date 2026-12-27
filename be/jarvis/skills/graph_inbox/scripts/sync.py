"""Lease one delegated inbox page and advance only after publication."""
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from pymongo import ReturnDocument

from jarvis.adapters import graph
from jarvis.core import cfg, db, decrypt, digest, encrypt, events, now
from jarvis.ingestion import Record, persist_record
from jarvis.retention import tick


def save(owner, **values):
    if not db.scrapers.update_one(owner, {'$set': values}).matched_count:
        raise RuntimeError('Lease lost')


def page(client, source, state, owner):
    link = graph.delta_url(decrypt(state['checkpoint'])) if state.get('checkpoint') else graph.FIRST
    token = decrypt(state['refresh']) if state.get('refresh') else source.refresh_token.get_secret_value()
    auth = graph.refresh(client, source.tenant, source.client_id, source.client_secret.get_secret_value(), token)
    if auth.get('refresh_token'):
        save(owner, refresh=encrypt(auth['refresh_token']))
    data = graph.delta(client, link, auth['access_token'])
    version = round(tick().timestamp() * 1000) * 1000
    rows = []
    for msg in data['value']:
        version += 1
        row = dict(source_id=source.source_id, record_id=msg['id'], source_version=version,
                   operation='delete' if '@removed' in msg else 'upsert',
                   provenance={'provider': 'graph', 'folder': 'inbox',
                               'url': msg.get('webLink'), 'updated': msg.get('lastModifiedDateTime')})
        if row['operation'] == 'upsert':
            row.update(content=(msg.get('subject') or '') + '\n' + (msg.get('bodyPreview') or ''),
                       access={'users': [source.user_id], 'resolved': True})
        rows.append(row)
    return dict(rows=rows, more='@odata.nextLink' in data,
                link=data.get('@odata.nextLink') or data['@odata.deltaLink'])


def sync(client, source):
    key = digest(cfg.org_id, source.source_id)
    identity = digest(source.tenant, source.client_id, source.user_id)
    db.scrapers.update_one({'_id': key}, {'$setOnInsert': {
        'due': now(), 'binding': identity, 'uid': source.user_id}}, upsert=True)
    owner = {'_id': key, 'lease': uuid4().hex}
    state = db.scrapers.find_one_and_update(
        {'_id': key, 'due': {'$lte': now()}, 'binding': identity},
        {'$set': {'lease': owner['lease'], 'due': now() + timedelta(minutes=3), 'uid': source.user_id}},
        return_document=ReturnDocument.AFTER)
    if not state:
        return
    if not db.users.find_one({'_id': source.user_id, 'org_id': cfg.org_id, 'profile': {'$exists': True}}, {'_id': 1}):
        raise ValueError('Unknown source owner')
    pending = page(client, source, state, owner)
    for row in pending['rows']:
        save(owner, due=now() + timedelta(minutes=3))
        try:
            record = Record.model_validate(row)
            if (record.source_id != source.source_id or
                    (record.access and record.access.users != [source.user_id])):
                raise HTTPException(403, 'Source binding changed')
            result = persist_record(record, graph_binding=identity, graph_lease=owner['lease'])
        except (HTTPException, ValidationError) as exc:
            status = exc.status_code if isinstance(exc, HTTPException) else 422
            if status >= 500:
                raise
            save(owner, blocked=status, due=None)
            return
        if result['status'] not in ('accepted', 'duplicate'):
            raise ValueError('No acknowledgment')
    save(owner, checkpoint=encrypt(pending['link']),
         due=now() + timedelta(seconds=0 if pending['more'] else source.interval_seconds))
    events.add(1, {'operation': 'scrape_page'})
