"""Grant a single SMTP delivery and accept only a correlated result."""
import logging
import secrets

from fastapi import HTTPException

from jarvis import invitations, onboarding_actions
from jarvis.connector_secrets import publish
from jarvis.core import cfg, db, decrypt, digest, mongo


def message_id(key):
    return '<' + digest(cfg.org_id, 'email-outbound', key) + '@jarvis.invalid>'


def claim():
    from jarvis.contact import authorized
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
        thread = {}
        if payload and job.get('contact'):
            # The encrypted MCP binding stays in BE. Administrator contacts have no MCP binding.
            body = decrypt(job['body'])
            if 'reply_owner' in body:
                from jarvis.enrollment import active_account
                account, email = active_account(job['uid'], session)
                if not account or account['owner'] != body['reply_owner'] or email != payload['email']:
                    payload = None
                thread = body['thread']
            if 'mcp' in body:
                access = authorized(job['uid'], body['mcp'], session)
                if not access or access.email != payload['email']:
                    payload = None
        settings = decrypt(accounts[job['service']]['settings'])
        if not payload or payload['email'] == settings['username']:
            logging.getLogger(__name__).warning('Email delivery denied due to changed recipient or configuration')
            invitations.finish(job, 'email', 'failure', session)
            return None
        if not job.get('contact'):
            onboarding_actions.issue(job, 'email', payload, session)
        subject = f'{cfg.site_name} message' if job.get('contact') else f'Welcome to {cfg.site_name}'
        return dict(job_id=job['_id'], lease=lease, config_id=job['service'],
                    message_id=message_id(job['_id']),
                    subject=thread.pop('subject', subject),
                    **thread,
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
        if not data.success:
            logging.getLogger(__name__).warning('SMTP submission failed or unconfirmed. No retry.')
        invitations.finish(job, 'email', 'success' if data.success else 'failure', session)
    with mongo.start_session() as session:
        session.with_transaction(record)
