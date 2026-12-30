"""Authorize personal collection leases, issue scoped grants and handle recovery."""
import secrets
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from pymongo import ReturnDocument

from jarvis import intervals, mail, mattermost
from jarvis.connector_secrets import publish
from jarvis.core import cfg, db, decrypt, digest, mongo, now

LEASE = timedelta(minutes=5)


def claim(platform):
    lease = secrets.token_urlsafe(32)
    with mongo.start_session() as session, session.start_transaction():
        result = take(platform, lease, session)
    # Commit the failed job state before reporting a broken binding to the worker.
    if isinstance(result, HTTPException):
        raise result
    return result


def take(platform, lease, session):
    from jarvis.mining import validate

    row = db.mining.find_one_and_update(
        {'org': cfg.org_id, 'platform': platform, 'status': {'$in': ['queued', 'running']},
         **intervals.due(platform, session)},
        {'$set': {'lease': digest(lease), 'due': now() + LEASE, 'status': 'running'},
         '$inc': {'attempts': 1}, '$unset': {'next_sync_from': ''}},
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
    except HTTPException as error:
        db.mining.update_one({'_id': row['_id'], 'lease': digest(lease)},
                             {'$set': {'status': 'failed', 'lease': None}}, session=session)
        return error
    credential_id = publish(platform, row['uid'], {'job_id': row['job_id'], 'credentials': credentials}, session)
    return dict(job_id=row['job_id'], user_id=row['uid'], lease=lease, config=config,
                credential_id=credential_id, checkpoint=decrypt(row['checkpoint']))


def locked(platform, job, lease, session=None):
    from jarvis.mining import grants, identity, slack_binding

    query = {'org': cfg.org_id, 'platform': platform, 'job_id': job,
             'status': 'running', 'lease': digest(lease), 'due': {'$gt': now()}}
    row = db.mining.find_one(query, session=session)
    if not row:
        raise HTTPException(409, 'Lease lost')
    selected = intervals.config_id(platform, row.get('config_id'))
    config = decrypt(row['config'])
    if row['_id'] != identity(row['uid'], platform, selected) or config.get('config_id') != selected:
        raise intervals.ContractError(f'{platform} personal grant does not match its owner or config_id.')
    if platform == 'slack':
        slack_binding(row, config, session)
    else:
        intervals.sync_seconds(platform, selected, session)
        if type(row.get('continuous')) is not bool or (platform == 'email' and not row['continuous']):
            raise intervals.ContractError(f'{platform} personal grant has invalid sync mode.')
    if platform not in grants(row['uid'], session):
        raise HTTPException(409, 'Lease lost')
    if platform == 'mattermost' and not mattermost.current_site(config, session):
        raise HTTPException(409, 'Mattermost site changed')
    if platform == 'email' and not mail.current_binding(row['uid'], config, session):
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
    if data.success and row.get('continuous') is True:
        seconds = intervals.sync_seconds(platform, row['config_id'])
        stamp = now()
        update(query, dict(status='queued', next_sync_from=stamp, due=stamp + timedelta(seconds=seconds),
                           job_id=uuid4().hex, attempts=0, lease=None))
        return
    retry = not data.success and data.retryable and row['attempts'] < 10
    update(query, dict(status='complete' if data.success else 'queued' if retry else 'failed',
                       due=now() + timedelta(seconds=min(900, 2 ** min(row['attempts'], 10))), lease=None))
