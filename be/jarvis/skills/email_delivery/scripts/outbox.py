"""Grant a single SMTP delivery and accept only a correlated result."""
import secrets

from fastapi import HTTPException

from jarvis import invitations, onboarding_actions
from jarvis.connector_secrets import publish
from jarvis.core import cfg, db, decrypt, digest, mongo


def claim():
    from jarvis.mail import sites

    lease = secrets.token_urlsafe(32)

    def take(session):
        accounts = {row['_id']: row for row in sites(session)}
        job = db.onboarding_outbox.find_one_and_update(
            {'org': cfg.org_id, 'service': {'$in': list(accounts)}, 'state': 'queued'},
            {'$set': {'state': 'granted', 'lease': digest(lease)}}, sort=[('created', 1)], session=session)
        if not job:
            return None
        payload = invitations.invitation_payload(job) if invitations.valid(job, 'email', session) else None
        settings = decrypt(accounts[job['service']]['settings'])
        if not payload or payload['email'] == settings['username']:
            invitations.finish(job, 'email', 'failure', session)
            return None
        if not job.get('contact'):
            onboarding_actions.issue(job, 'email', payload, session)
        return dict(job_id=job['_id'], lease=lease, config_id=job['service'],
                    subject='Jarvis message' if job.get('contact') else 'Welcome to Jarvis',
                    recipient=payload.pop('email'), **payload,
                    credential_id=publish('email', job['uid'], {
                        'job_id': job['_id'], 'credentials': {'password': settings['password']}}, session),
                    **{k: settings[k] for k in ('smtp_host', 'smtp_port', 'username')})

    with mongo.start_session() as session:
        return session.with_transaction(take)


def result(job_id, data):
    from jarvis.mail import scope

    def record(session):
        job = db.onboarding_outbox.find_one({'org': cfg.org_id, '_id': job_id, 'state': 'granted',
                                             'lease': digest(data.lease)}, session=session)
        if not job or not db.channel_services.find_one({**scope(), '_id': job['service']}, session=session):
            raise HTTPException(409, 'Unknown email grant')
        invitations.finish(job, 'email', 'success' if data.success else 'failure', session)
    with mongo.start_session() as session:
        session.with_transaction(record)
