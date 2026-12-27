"""Persist an authorized import page before acknowledging its checkpoint."""
import json

from fastapi import HTTPException
from jarvis_common.mongo import Page as PageDocument

from jarvis.core import cfg, count, db, decrypt, digest, encrypt, mongo, now
from jarvis.retention import tick
from jarvis.skills.collection_claim.scripts.jobs import LEASE, locked, update


def commit_page(platform, job_id, data):
    if len(json.dumps(data.checkpoint)) > 500000:
        raise HTTPException(422, 'Checkpoint too large')
    fingerprint = digest(data.model_dump(exclude={'lease'}))

    from jarvis.imports import resources, write
    from jarvis.record_access import import_binding

    _, row = locked(platform, job_id, data.lease)
    pid = digest(row['_id'], job_id, data.page_id)
    previous = db.pages.find_one({'_id': pid})
    if previous:
        if previous['hash'] != fingerprint:
            raise HTTPException(409, 'Conflicting page')
        return
    if any((item.operation == 'upsert') != (item.content is not None) for item in data.records):
        raise HTTPException(422, 'Invalid operation')
    source = 'mining:' + platform + ':' + row['uid']
    config = decrypt(row['config'])
    binding = import_binding(platform, config)
    epoch = row.get('grant_epoch')
    scope = {'platform': platform, 'grant': row['_id'], 'epoch': epoch, 'binding': binding}

    def check():
        _, current = locked(platform, job_id, data.lease)
        if current['config'] != row['config'] or current['checkpoint'] != row['checkpoint']:
            raise HTTPException(409, 'Import scope or checkpoint changed')

    if data.records:
        # One increasing version range per page. A delayed request cannot replace
        # a newer page, and identical page replays preserve original storage times.
        base = round(tick().timestamp() * 1000) * 1000
        with resources() as stores:
            for n, item in enumerate(data.records):
                check()
                key = digest(cfg.org_id, source, epoch, row.get('config_id'), item.record_id)
                users = [row['uid']] if item.operation == 'upsert' else []
                body = dict(item.model_dump(), source_id=source, source_version=base + n, binding=binding, grant_epoch=epoch,
                            access={'resolved': True, 'users': users})
                write(stores, key, body, users, scope=dict(scope, channel=item.provenance.get('channel_id')),
                      check=check, automatic=True)

    def commit(session):
        query, current = locked(platform, job_id, data.lease, session)
        if current['config'] != row['config'] or current['checkpoint'] != row['checkpoint']:
            raise HTTPException(409, 'Import scope or checkpoint changed')
        db.pages.insert_one(PageDocument(_id=pid, uid=row['uid'], hash=fingerprint), session=session)
        count('accepted', session, amount=len(data.records))
        update(query, {'checkpoint': encrypt(data.checkpoint), 'due': now() + LEASE}, session)

    with mongo.start_session() as session:
        session.with_transaction(commit)
