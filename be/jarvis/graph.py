"""Delegated Outlook Inbox delta synchronization with durable page replay."""
import time
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pymongo import ReturnDocument

from .core import cfg, db, deleted, decrypt, digest, encrypt, events, now, http_url, tracer

FIRST = ('https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta'
         '?$select=id,subject,bodyPreview,webLink,lastModifiedDateTime')


def save(owner, **values):
    if not db.scrapers.update_one(owner, {'$set': values}).matched_count:
        raise RuntimeError('Lease lost')


def refresh(client, source, state, owner):
    token = decrypt(state['refresh']) if state.get('refresh') else source.refresh_token.get_secret_value()
    result = client.post('https://login.microsoftonline.com/' + source.tenant + '/oauth2/v2.0/token',
                         data={'grant_type': 'refresh_token', 'refresh_token': token,
                               'client_id': source.client_id,
                               'client_secret': source.client_secret.get_secret_value()})
    auth = result.raise_for_status().json()
    if auth.get('refresh_token'):
        save(owner, refresh=encrypt(auth['refresh_token']))
    return auth['access_token']


def page(client, source, state, owner):
    link = decrypt(state['checkpoint']) if state.get('checkpoint') else FIRST
    target = urlsplit(link)
    if target.scheme != 'https' or target.netloc != 'graph.microsoft.com':
        raise ValueError('Unexpected Graph host')
    token = refresh(client, source, state, owner)
    response = client.get(http_url(link), headers={
        'Authorization': 'Bearer ' + token,
        'Prefer': 'odata.maxpagesize=20, IdType="ImmutableId"'})
    data = response.raise_for_status().json()
    version = state.get('version', 0)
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
    pending = dict(rows=rows, version=version, more='@odata.nextLink' in data,
                   link=data.get('@odata.nextLink') or data['@odata.deltaLink'])
    save(owner, pending=encrypt(pending))
    return pending


def sync(client, ingest, source):
    key = digest(cfg.org_id, source.source_id)
    identity = digest(source.tenant, source.client_id, source.user_id)
    if deleted(source.user_id):
        db.scrapers.delete_one({'_id': key, 'binding': identity})
        return
    db.scrapers.update_one({'_id': key}, {'$setOnInsert': {
        'due': now(), 'binding': identity, 'uid': source.user_id}}, upsert=True)
    owner = {'_id': key, 'lease': uuid4().hex}
    state = db.scrapers.find_one_and_update(
        {'_id': key, 'due': {'$lte': now()}, 'binding': identity},
        {'$set': {'lease': owner['lease'], 'due': now() + timedelta(minutes=3), 'uid': source.user_id}},
        return_document=ReturnDocument.AFTER)
    if not state:
        return
    if not db.users.find_one({'_id': source.user_id, 'org_id': cfg.org_id}, {'_id': 1}):
        raise ValueError('Unknown source owner')
    pending = decrypt(state['pending']) if state.get('pending') else page(client, source, state, owner)
    for row in pending['rows']:
        save(owner, due=now() + timedelta(minutes=3))
        result = ingest.post(cfg.ingest_url + '/api/v1/ingest', json=row,
                             headers={'Authorization': 'Bearer ' + source.token.get_secret_value()})
        if result.status_code in (400, 401, 403, 409, 422):
            save(owner, blocked=result.status_code, due=None)
            return
        if result.raise_for_status().json()['status'] not in ('accepted', 'duplicate'):
            raise ValueError('No acknowledgment')
    save(owner, pending=None, checkpoint=encrypt(pending['link']), version=pending['version'],
         due=now() + timedelta(seconds=0 if pending['more'] else source.interval_seconds))
    events.add(1, {'operation': 'scrape_page'})


def scrape_loop():
    if cfg.graph_sources and not cfg.ingest_url:
        raise RuntimeError('INGEST_URL is required for configured Graph sources')
    # Keep private service traffic independent of external Graph proxy settings.
    with (httpx.Client(timeout=25) as client,
          httpx.Client(timeout=25, trust_env=False, follow_redirects=False) as ingest):
        while True:
            for source in cfg.graph_sources:
                try:
                    with tracer.start_as_current_span('scrape', record_exception=False,
                                                      set_status_on_exception=False):
                        sync(client, ingest, source)
                except Exception:
                    events.add(1, {'operation': 'scrape_error'})
                    print('Graph sync deferred', flush=True)
            time.sleep(3)
