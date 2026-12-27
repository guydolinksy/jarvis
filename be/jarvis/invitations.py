"""One durable direct invitation per configured service and onboarding request."""
import asyncio
import hashlib
from uuid import uuid4

import httpx

from jarvis_common.mongo import Invitation

from .core import cfg, db, decrypt, encrypt, events, mongo, now
from .enrollment import scope
from .identity import directory, directory_email, standalone
from . import onboarding_actions, telegram, telegram_buttons


def sender_config(platform):
    return {'jabber': cfg.jabber_url, 'teams': cfg.teams_url, 'telegram': cfg.telegram_url}[platform]


def sender_ready(platform):
    return platform in cfg.connectors_enabled and (platform in ('email', 'slack', 'mattermost')
                                                    or bool(sender_config(platform)))


def queue(uid, cohort, session):
    from .channels import connector_name, scope as service_scope, trusted
    from .resources import onboarding_skills

    email = directory_email(uid, session)
    if not email and not standalone(uid, session):
        return []
    # Every enrollment and repeat reaches this transaction, even without
    # welcome text, a configured destination or a successful platform send.
    skills = onboarding_skills(uid, session)
    if not cfg.jibre_url:
        # This deployment has no native skill installer. Keep the cohort greeting.
        skills = []
    text = decrypt(cohort['onboarding_message'])
    if not text.strip() and not skills:
        return []
    body = dict(text=text, skills=skills)
    queued = []
    delivery = {}
    for entry in db.channel_services.find({**scope(), 'platform': {'$in': cfg.connectors_enabled}}, session=session):
        key, platform = entry['_id'], entry['platform']
        if not email and platform != 'telegram':
            continue
        settings = decrypt(entry['settings'])
        if settings.get('pending_edit'):
            # A pending service identity cannot be used as a destination.
            continue
        job_id = uuid4().hex
        created = now()
        instance, account = service_scope(platform, settings)
        if platform == 'telegram' and not telegram.linked(key, account, uid, email, session):
            continue
        delivery[key] = dict(job_id=job_id, platform=platform, status='initiated', updated_at=created,
                             destination=encrypt(dict(instance=instance, account=account)))
        ready = sender_ready(platform)
        if (not ready or not trusted(platform, settings)
                or platform in ('teams', 'email') and email == settings['username']):
            delivery[key]['status'] = 'failure'
            continue
        db.onboarding_outbox.insert_one(Invitation(
            _id=job_id, service=key, uid=uid, **scope(), state='installing' if skills else 'queued',
            configuration=hashlib.sha256(entry['settings']).hexdigest(),
            created=created,
            body=encrypt(body), **({'email': encrypt(email)} if platform != 'telegram' else {})), session=session)
        queued.append(connector_name(entry))
    if delivery:
        # Supersede prior requests only when a new attempt actually exists.
        current = [item['job_id'] for item in delivery.values()]
        db.onboarding_outbox.delete_many({**scope(), 'uid': uid, 'configuration': {'$exists': True}, 'contact': {'$ne': True},
                                         '_id': {'$nin': current}}, session=session)
        db.users.update_one({'_id': uid, 'org_id': cfg.org_id},
                            {'$set': {'invitation_delivery': delivery}}, upsert=True, session=session)
    return queued


def release_highlights(uid, owner, installed, session):
    """Release only this owner's pending welcomes alongside the completed enrollment revision."""
    from .enrollment import active
    from .native_skills import canonical
    from .resources import onboarding_skills

    waiting = {**scope(), 'uid': uid, 'state': 'installing'}
    jobs = list(db.onboarding_outbox.find(waiting, session=session))
    if not jobs:
        return
    account = active(uid, session)
    if not account or account['owner'] != owner:
        raise RuntimeError('Onboarding owner changed')
    current = {(skill['name'], skill['message']) for skill in onboarding_skills(uid, session, assign=False)
               if canonical(skill['name']) in installed}
    for job in jobs:
        body = decrypt(job['body'])
        body['skills'] = [skill for skill in body['skills'] if (skill['name'], skill['message']) in current]
        if not body['skills'] and not body['text'].strip():
            service = db.channel_services.find_one({**scope(), '_id': job['service']}, session=session)
            finish(job, service['platform'] if service else None, 'failure', session)
            continue
        db.onboarding_outbox.update_one({**waiting, '_id': job['_id']},
            {'$set': {'body': encrypt(body), 'state': 'queued'}}, session=session)


def finish(job, platform, status, session):
    if status == 'failure' and platform in ('slack', 'teams', 'jabber', 'email'):
        db.onboarding_actions.delete_one({'_id': job['_id'], **scope(), 'uid': job['uid']}, session=session)
    path = 'invitation_delivery.' + job['service']
    db.users.update_one({'_id': job['uid'], 'org_id': cfg.org_id,
                         path + '.job_id': job['_id'], path + '.status': 'initiated'},
                        {'$set': {path + '.status': status, path + '.updated_at': now()}}, session=session)
    db.onboarding_outbox.delete_one({'_id': job['_id']}, session=session)


def invalidate(platform, key, session):
    # Configuration changes revoke unsent requests, never infer a granted send failed.
    query = {**scope(), 'service': key, 'state': {'$in': ['installing', 'queued', 'claimed']}}
    for job in db.onboarding_outbox.find(query, session=session):
        if 'configuration' in job:
            finish(job, platform, 'failure', session)
        else:
            db.onboarding_outbox.delete_one({'_id': job['_id']}, session=session)


def invitation_payload(job):
    from .resources import links
    body = decrypt(job['body'])
    if not isinstance(body, dict):
        return None
    text, skills = body.get('text'), body.get('skills')
    if not isinstance(text, str) or not isinstance(skills, list) or not (text.strip() or skills):
        return None
    skills = [dict(skill, message=links(skill['message'])) for skill in skills]
    return dict(text=text, skills=skills, **({'email': decrypt(job['email'])} if job.get('email') else {}))


def valid(job, platform, session):
    from .channels import trusted

    entry = db.channel_services.find_one({**scope(), '_id': job['service'], 'platform': platform}, session=session)
    if not entry or hashlib.sha256(entry['settings']).hexdigest() != job['configuration']:
        return False
    settings = decrypt(entry['settings'])
    if platform == 'telegram':
        return (job['org'] == cfg.org_id and trusted(platform, settings)
                and bool(directory_email(job['uid'], session) or standalone(job['uid'], session)))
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

    url = sender_config(platform)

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
        if platform == 'telegram':
            peer = telegram.linked(job['service'], account, job['uid'], directory_email(job['uid'], session), session)
            if not peer:
                finish(job, platform, 'failure', session)
                return None
            payload['recipient'] = peer
            payload['callback_data'] = telegram_buttons.issue(job, account, peer, payload['skills'], session)
        else:
            onboarding_actions.issue(job, platform, payload, session)
        return job, dict(payload, instance=instance, account=account)

    async def send(client, job, args):
        try:
            response = await client.post(url + '/onboarding', headers={'X-Jarvis-Config-Id': job['service']},
                                         json=args)
            reply = response.json()
            if response.status_code != 200 or not isinstance(reply, dict):
                raise ValueError

            def record(session):
                if args.get('skill_urls') and reply.get('status') == 'success':
                    onboarding_actions.receipt(job, platform, reply, session)
                elif reply not in ({'status': 'success'}, {'status': 'failure'}):
                    raise ValueError
                finish(job, platform, reply['status'], session)

            with mongo.start_session() as session:
                session.with_transaction(record)
        except Exception:
            events.add(1, {'operation': platform + '_invitation_unconfirmed'})

    async def run():
        pending = set()
        async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(30, read=None),
                                     limits=httpx.Limits(max_connections=None)) as client:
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
