"""Delegate a single sendMail submission under the current mailbox lease."""
import logging

import httpx
from fastapi import HTTPException

from jarvis.adapters import graph
from jarvis.core import cfg, db, decrypt, events, now
from jarvis.graph_accounts import selector
from jarvis.identity import directory_email
from jarvis.mail import mailbox, service_recipient
from .service import fresh, verified as verified_message
from .sync import access, acquire


def release(state, owner):
    schedule = {'due': state['due'], 'lease': None}
    if 'next_sync_from' in state:
        schedule['next_sync_from'] = state['next_sync_from']
    db.scrapers.update_one(owner, {'$set': schedule})


def personal(uid, request):
    key, channel, text = request.connector, request.channel, request.text
    service = request.identity == 'assistant'
    try:
        recipient = mailbox(channel)
    except HTTPException:
        return 422, {'error': 'invalid'}
    if not uid or (service and not service_recipient(uid, channel)):
        return 403, {'error': 'forbidden'}
    state, owner = acquire(selector(key, None if service else uid), sending=True)
    if not state:
        return 403, {'error': 'forbidden'}
    submitted = False
    try:
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
            token = access(client, state, owner, sending=True)
            if service and decrypt(state['mailbox']) == recipient:
                return 403, {'error': 'forbidden'}
            if not fresh(client, token, recipient, request.at):
                return 409, {'error': 'stale'}
            if not db.scrapers.find_one({**owner, 'allow_send': True, 'due': {'$gt': now()}}):
                return 403, {'error': 'forbidden'}
            submitted = True
            graph.send_mail(client, token, recipient, text, subject=f'{cfg.site_name} message')
        return 202, {'status': 'submitted', 'delivery': 'unconfirmed'}
    except Exception:
        return (502, {'error': 'uncertain'}) if submitted else (424, {'error': 'freshness_unavailable'})
    finally:
        release(state, owner)


def deliver(client, key):
    from jarvis.contact import authorized

    queued = {'org': cfg.org_id, 'service': key, 'state': 'graph_queued', 'contact': True}
    if not db.onboarding_outbox.find_one(queued, {'_id': 1}):
        return
    state, owner = acquire(selector(key), sending=True)
    if not state:
        return
    try:
        token = access(client, state, owner, sending=True)
        # Consume once before submission. A lost response cannot trigger a repeat.
        job = db.onboarding_outbox.find_one_and_delete(queued, sort=[('created', 1)])
        if not job:
            return
        body, email = decrypt(job['body']), decrypt(job['email'])
        if (state['account'] != body['account'] or decrypt(state['mailbox']) == email
                or directory_email(job['uid']) != email):
            raise HTTPException(403)
        if body['authorization'] is not None:
            verified = authorized(job['uid'], body['authorization'], None)
            if not verified or verified.email != email:
                raise HTTPException(403)
        if not db.scrapers.find_one({**owner, 'allow_send': True, 'due': {'$gt': now()}}, {'_id': 1}):
            raise HTTPException(403)
        if 'graph' in body:
            from jarvis.enrollment import active_account
            from jarvis.graph_accounts import site
            from jarvis.skills.email_delivery.scripts.inbox import revision
            account, address = active_account(job['uid'])
            source = body['graph']
            if (not account or account['owner'] != body['reply_owner'] or address != email
                    or state['binding'] != source['binding'] or revision(site(key)) != job['configuration']):
                raise HTTPException(403)
            original = graph.message(client, token, source['id'])
            msg = verified_message(original, decrypt(state['mailbox']))
            if (not msg or original['id'] != source['id'] or msg.sender != email
                    or msg.message_id != body['thread']['in_reply_to']):
                raise HTTPException(403)
            if not db.scrapers.find_one({**owner, 'allow_send': True, 'due': {'$gt': now()}}):
                raise HTTPException(403)
            graph.reply(client, token, source['id'], email, body['text'])
        else:
            graph.send_mail(client, token, email, body['text'], subject=f'{cfg.site_name} message')
        events.add(1, {'operation': 'graph_send_accepted'})
    except Exception:
        logging.getLogger(__name__).warning('Graph delivery failed or unconfirmed. No repeat after claim.')
        events.add(1, {'operation': 'graph_send_unconfirmed'})
    finally:
        release(state, owner)
