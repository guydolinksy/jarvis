"""One durable direct invitation per enabled service and onboarding request."""
import hashlib
from datetime import timedelta
from uuid import uuid4

from jarvis_common.mongo import Invitation

from .core import cfg, db, decrypt, encrypt, events, mongo, now
from .enrollment import directory, scope


def queue(uid, suggestions, session):
    from .channels import service_key, trusted

    email = directory(session).get(uid)
    if not email:
        return []
    text = 'Welcome! Sign in to get started at ' + cfg.public_url + '/'
    if suggestions:
        text += ' Suggested connections: ' + ', '.join(suggestions) + '.'
    queued = []
    for platform in ('jabber', 'mattermost', 'slack'):
        key = service_key(platform)
        entry = db.channel_services.find_one({'_id': key}, session=session)
        if not entry:
            continue
        settings = decrypt(entry['settings'])
        if not settings.get('enabled') or not trusted(platform, settings):
            continue
        if platform == 'jabber':
            if not (cfg.jabber_mcp_url and cfg.jabber_config_token and cfg.jabber_mcp_token):
                continue
        elif platform not in cfg.worker_tokens:
            continue
        db.onboarding_outbox.insert_one(Invitation(
            _id=uuid4().hex, service=key, uid=uid, **scope(), state='queued',
            configuration=hashlib.sha256(entry['settings']).hexdigest(),
            created=now(), expires=now() + timedelta(minutes=10),
            email=encrypt(email), body=encrypt(text)), session=session)
        queued.append(platform)
    return queued


def valid(job, platform, session):
    from .channels import trusted

    entry = db.channel_services.find_one({'_id': job['service']}, session=session)
    if not entry or hashlib.sha256(entry['settings']).hexdigest() != job['configuration']:
        return False
    settings = decrypt(entry['settings'])
    return (job.get('email') and job['issuer'] == cfg.oidc_issuer and job['org'] == cfg.org_id
            and settings.get('enabled') and trusted(platform, settings)
            and directory(session).get(job['uid']) == decrypt(job['email']))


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
    def expand(session):
        row = db.enrollments.find_one_and_update(
            {**scope(), 'pending_invitation': {'$exists': True}},
            {'$unset': {'pending_invitation': ''}}, session=session)
        if not row:
            return False
        person = db.people.find_one({'_id': row['_id'], **scope(), 'expires': {'$gt': now()}},
                                    {'groups': 1}, session=session)
        if person and person.get('groups') and db.groups.find_one(
                {**scope(), 'enabled': True, 'group_id': {'$in': decrypt(person['groups'])}},
                {'_id': 1}, session=session):
            queue(row['_id'], row['pending_invitation'], session)
        return True

    while not stop.is_set():
        try:
            with mongo.start_session() as session:
                if session.with_transaction(expand):
                    continue
        except Exception:
            events.add(1, {'operation': 'invitation_deferred'})
        stop.wait(2)


def jabber_loop(stop):
    from .channels import bind, lookup, mapped, refresh, service_key, scope as service_scope
    from .jabber import call_sender

    def take(session):
        query = {**scope(), 'service': service_key('jabber'), 'state': 'queued', 'expires': {'$gt': now()}}
        if not db.onboarding_outbox.find_one(query, {'_id': 1}, session=session):
            return None
        addresses = directory(session)
        row, policy, routes = refresh('jabber', session, addresses)
        peers = {item['uid']: peer for peer, item in mapped(row, addresses).items()}
        # Wait for the connector's own lookup before consuming the one-shot job.
        job = db.onboarding_outbox.find_one_and_delete(
            {**query, 'uid': {'$in': list(peers)}},
            sort=[('created', 1)], session=session)
        if not job:
            return None
        if not valid(job, 'jabber', session):
            return None
        entry = db.channel_services.find_one({'_id': job['service']}, session=session)
        instance, account = service_scope('jabber', decrypt(entry['settings']))
        peer = peers[job['uid']]
        route = routes.get(peer)
        if route and not lookup('jabber', policy, peer, peer, None, session):
            bind(policy, peer, peer, route, session, onboarding=True)
        return dict(email=decrypt(job['email']), text=decrypt(job['body']), instance=instance, account=account)

    while not stop.is_set():
        try:
            with mongo.start_session() as session:
                args = session.with_transaction(take)
            if args:
                # Consume before the external write. Never repeat an uncertain send.
                call_sender('send_onboarding_email', args)
                continue
        except Exception:
            events.add(1, {'operation': 'jabber_invitation_unconfirmed'})
        stop.wait(2)
