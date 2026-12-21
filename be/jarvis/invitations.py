"""One durable direct invitation per configured service and onboarding request."""
import asyncio
import hashlib
from uuid import uuid4

import httpx

from jarvis_common.mongo import Invitation

from .core import cfg, db, decrypt, encrypt, events, mongo, now
from .enrollment import scope
from .identity import directory, directory_email


def sender_config(platform):
    if platform == 'teams':
        return cfg.teams_mcp_url, cfg.teams_mcp_token, cfg.teams_config_token
    if platform == 'jabber':
        return cfg.jabber_mcp_url, cfg.jabber_mcp_token, cfg.jabber_config_token
    raise ValueError('Unknown MCP sender')


def sender_ready(platform):
    return all(sender_config(platform))


def queue(uid, cohort, session):
    from .channels import connector_name, scope as service_scope, trusted
    from .resources import invitation_skills

    text = decrypt(cohort['onboarding_message'])
    skills = list(invitation_skills(uid, session))
    if not text.strip() and not skills:
        return []
    body = dict(text=text, skills=skills)
    email = directory_email(uid, session)
    queued = []
    delivery = {}
    for entry in db.channel_services.find({**scope(), 'platform': {'$in': cfg.connectors_enabled}}, session=session):
        key, platform = entry['_id'], entry['platform']
        settings = decrypt(entry['settings'])
        if settings.get('pending_edit'):
            # A pending service identity cannot be used as a destination.
            continue
        job_id = uuid4().hex
        created = now()
        instance, account = service_scope(platform, settings)
        delivery[key] = dict(job_id=job_id, platform=platform, status='initiated', updated_at=created,
                             destination=encrypt(dict(instance=instance, account=account)))
        ready = sender_ready(platform) if platform in ('jabber', 'teams') else cfg.worker_tokens.get(platform)
        if (not email or not ready or not trusted(platform, settings)
                or platform == 'teams' and email not in settings['allowed_recipients']):
            delivery[key]['status'] = 'failure'
            continue
        db.onboarding_outbox.insert_one(Invitation(
            _id=job_id, service=key, uid=uid, **scope(), state='queued',
            configuration=hashlib.sha256(entry['settings']).hexdigest(),
            created=created,
            email=encrypt(email), body=encrypt(body)), session=session)
        queued.append(connector_name(entry))
    if delivery:
        # Supersede prior requests only when a new attempt actually exists.
        current = [item['job_id'] for item in delivery.values()]
        db.onboarding_outbox.delete_many({**scope(), 'uid': uid, 'configuration': {'$exists': True},
                                         '_id': {'$nin': current}}, session=session)
        db.users.update_one({'_id': uid, 'org_id': cfg.org_id},
                            {'$set': {'invitation_delivery': delivery}}, upsert=True, session=session)
    return queued


def finish(job, platform, status, session):
    path = 'invitation_delivery.' + job['service']
    db.users.update_one({'_id': job['uid'], 'org_id': cfg.org_id,
                         path + '.job_id': job['_id'], path + '.status': 'initiated'},
                        {'$set': {path + '.status': status, path + '.updated_at': now()}}, session=session)
    db.onboarding_outbox.delete_one({'_id': job['_id']}, session=session)


def invalidate(platform, key, session):
    # Configuration changes revoke unsent requests, never infer a granted send failed.
    query = {**scope(), 'service': key, 'state': {'$in': ['queued', 'claimed']}}
    for job in db.onboarding_outbox.find(query, session=session):
        if 'configuration' in job:
            finish(job, platform, 'failure', session)
        else:
            db.onboarding_outbox.delete_one({'_id': job['_id']}, session=session)


def invitation_payload(job):
    body = decrypt(job['body'])
    if not isinstance(body, dict):
        return None
    text, skills = body.get('text'), body.get('skills')
    if not isinstance(text, str) or not isinstance(skills, list) or not (text.strip() or skills):
        return None
    return dict(email=decrypt(job['email']), text=text, skills=skills)


def valid(job, platform, session):
    from .channels import trusted

    entry = db.channel_services.find_one({**scope(), '_id': job['service'], 'platform': platform}, session=session)
    if not entry or hashlib.sha256(entry['settings']).hexdigest() != job['configuration']:
        return False
    settings = decrypt(entry['settings'])
    return (job.get('email') and job['org'] == cfg.org_id
            and trusted(platform, settings)
            and directory_email(job['uid'], session) == decrypt(job['email']))


def prepare(job, platform, row, policy, routes, data, session):
    from .channels import bind, lookup, mapped

    if not valid(job, platform, session):
        return False
    peer = data.recipient
    identity = mapped(row, directory(session)).get(peer)
    if not identity or identity['uid'] != job['uid']:
        return False
    route = routes.get(peer)
    if route and route['uid'] != job['uid']:
        return False
    previous = lookup(platform, policy, data.channel_id, peer, None, session)
    if route and not previous:
        bind(policy, data.channel_id, peer, route, session, onboarding=True)
    return True


def fanout_loop(stop):
    from . import primary

    def expand(session):
        row = db.enrollments.find_one_and_update(
            {'org': cfg.org_id, 'pending_invitation': {'$exists': True}},
            {'$unset': {'pending_invitation': ''}}, session=session)
        if not row:
            return False
        if directory_email(row['_id'], session):
            queue(row['_id'], row['pending_invitation'], session)
        return True

    while not stop.is_set():
        progressed = False
        for callback, operation in ((expand, 'invitation_deferred'), (primary.expand, 'private_reply_error')):
            try:
                with mongo.start_session() as session:
                    progressed |= session.with_transaction(callback)
            except Exception:
                events.add(1, {'operation': operation})
        if not progressed:
            stop.wait(2)


def sender_loop(stop, platform):
    from .channels import bind, lookup, mapped, refresh, scope as service_scope

    url, token, _ = sender_config(platform)

    def take(session):
        accounts = db.channel_services.distinct('_id', {**scope(), 'platform': platform},
                                               session=session)
        job = db.onboarding_outbox.find_one_and_delete(
            {**scope(), 'service': {'$in': accounts}, 'state': 'queued'},
            sort=[('created', 1)], session=session)
        if not job:
            return None
        payload = invitation_payload(job) if valid(job, platform, session) else None
        if not payload:
            finish(job, platform, 'failure', session)
            return None
        if platform == 'jabber':
            addresses = directory(session)
            row, policy, routes = refresh(platform, job['service'], session, addresses)
            peer = next((k for k, v in mapped(row, addresses).items() if v['uid'] == job['uid']), None)
            route = routes.get(peer)
            if route and not lookup(platform, policy, peer, peer, None, session):
                bind(policy, peer, peer, route, session, onboarding=True)
        entry = db.channel_services.find_one({**scope(), '_id': job['service'], 'platform': platform}, session=session)
        instance, account = service_scope(platform, decrypt(entry['settings']))
        return job, dict(payload, instance=instance, account=account)

    async def send(client, job, args):
        try:
            response = await client.post(url, headers={'X-Jarvis-Config-Id': job['service']}, json={
                'jsonrpc': '2.0', 'id': job['_id'], 'method': 'tools/call',
                'params': {'name': 'send_onboarding_email', 'arguments': args}})
            reply = response.raise_for_status().json()
            result = reply['result']
            content = result['content']
            if (reply['id'] != job['_id'] or result.get('isError') or len(content) != 1
                    or content[0]['type'] != 'text' or content[0]['text'] not in ('success', 'failure')):
                raise ValueError
            with mongo.start_session() as session:
                session.with_transaction(lambda tx: finish(job, platform, content[0]['text'], tx))
        except Exception:
            events.add(1, {'operation': platform + '_invitation_unconfirmed'})

    async def run():
        pending = set()
        async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(30, read=None),
                                     limits=httpx.Limits(max_connections=None), headers={
                'Authorization': 'Bearer ' + token.get_secret_value(),
                'Accept': 'application/json, text/event-stream',
                'MCP-Protocol-Version': '2025-06-18'}) as client:
            while not stop.is_set():
                try:
                    with mongo.start_session() as session:
                        item = session.with_transaction(take)
                    if item:
                        task = asyncio.create_task(send(client, *item))
                        pending.add(task)
                        task.add_done_callback(pending.discard)
                        await asyncio.sleep(0)
                        continue
                except Exception:
                    events.add(1, {'operation': platform + '_invitation_deferred'})
                await asyncio.sleep(2)

    asyncio.run(run())
