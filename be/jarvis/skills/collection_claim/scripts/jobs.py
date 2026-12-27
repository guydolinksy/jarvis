"""Authorize personal collection leases, issue scoped grants and handle recovery."""
import secrets
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from pymongo import ReturnDocument

from jarvis import mail, mattermost
from jarvis.connector_secrets import publish
from jarvis.core import cfg, db, decrypt, digest, mongo, now

LEASE = timedelta(seconds=300)


def claim(platform):
    from jarvis.mining import validate

    lease = secrets.token_urlsafe(32)
    with mongo.start_session() as session, session.start_transaction():
        row = db.mining.find_one_and_update(
            {'org': cfg.org_id, 'platform': platform, 'status': {'$in': ['queued', 'running']},
             'due': {'$lte': now()}}, {'$set': {'lease': digest(lease), 'due': now() + LEASE,
                                                'status': 'running'}, '$inc': {'attempts': 1}},
            sort=[('due', 1)], return_document=ReturnDocument.AFTER, session=session)
        if not row:
            return None
        try:
            _, row = locked(platform, row['job_id'], lease, session)
            credentials = decrypt(row['credentials'])
            config = decrypt(row['config'])
            if platform == 'email':
                credentials = {'password': mail.password(credentials.get('password'))}
                config = {k: config[k] for k in ('config_id', 'imap_host', 'imap_port', 'username')}
            else:
                credentials.pop('pat_id', None)
                config = validate(platform, config, credentials, uid=row['uid'], stored=True, session=session)
                config.pop('identity', None)
        except HTTPException:
            db.mining.update_one({'_id': row['_id'], 'lease': digest(lease)},
                                 {'$set': {'status': 'failed', 'lease': None}}, session=session)
            return None
        credential_id = publish(platform, row['uid'], {'job_id': row['job_id'], 'credentials': credentials}, session)
        return dict(job_id=row['job_id'], user_id=row['uid'], lease=lease, config=config,
                    credential_id=credential_id, checkpoint=decrypt(row['checkpoint']))


def locked(platform, job, lease, session=None):
    from jarvis.mining import grants, identity

    query = {'org': cfg.org_id, 'platform': platform, 'job_id': job,
             'status': 'running', 'lease': digest(lease), 'due': {'$gt': now()}}
    row = db.mining.find_one(query, session=session)
    if not row or platform not in grants(row['uid'], session):
        raise HTTPException(409, 'Lease lost')
    if platform == 'mattermost' and not mattermost.current_site(decrypt(row['config']), session):
        raise HTTPException(409, 'Mattermost site changed')
    if platform == 'email':
        config = decrypt(row['config'])
        if (row['_id'] != identity(row['uid'], platform, row['config_id'])
                or config.get('config_id') != row['config_id'] or not mail.current_binding(row['uid'], config, session)):
            raise HTTPException(409, 'Mailbox changed')
    return query, row


def update(query, values, session=None):
    if not db.mining.update_one(query, {'$set': values}, session=session).matched_count:
        raise HTTPException(409, 'Lease lost')


def heartbeat(platform, job_id, data):
    query, _ = locked(platform, job_id, data.lease)
    update(query, {'due': now() + LEASE})


def finish(platform, job_id, data):
    query, row = locked(platform, job_id, data.lease)
    if data.success and row.get('continuous'):
        update(query, dict(status='queued', due=now() + timedelta(minutes=5), job_id=uuid4().hex,
                           attempts=0, lease=None))
        return
    retry = not data.success and data.retryable and row['attempts'] < 10
    update(query, dict(status='complete' if data.success else 'queued' if retry else 'failed',
                       due=now() + timedelta(seconds=min(900, 2 ** min(row['attempts'], 10))), lease=None))
