"""One durable direct invitation per enabled service and onboarding request."""
import hashlib
import re
from datetime import timedelta
from uuid import uuid4

from .core import cfg, db, decrypt, encrypt, events, mongo, now
from .enrollment import scope


def destination(platform, settings, uid, session):
    from .auth import issuer_settings
    from .channels import PATTERNS, scope as service_scope

    instance, account = service_scope(platform, settings)
    claim = settings.get('identity_claim')
    # Include users without LibreChat accounts in ambiguity checks. A directory
    # invitation does not authorize inbound routing or create a conversation.
    owners = {}
    if claim:
        query = {**scope(), 'revision': issuer_settings()['revision'], 'expires': {'$gt': now()}}
        for row in db.memberships.find(query, {'identities': 1}, session=session):
            if row.get('identities'):
                attr = decrypt(row['identities']).get(claim, {})
                if attr.get('instance') == instance:
                    owners[row['_id']] = [attr['id']]
    else:
        query = {**scope(), 'source': 'scim', 'expires': {'$gt': now()}}
        for row in db.people.find(query, {'ims': 1}, session=session):
            if row.get('ims'):
                owners[row['_id']] = [v['value'] for v in decrypt(row['ims'])
                                      if v['type'] == platform and v['instance'] == instance]
    ids = owners.get(uid, [])
    if len(ids) != 1 or not isinstance(ids[0], str):
        return None
    normalize = str.lower if platform == 'jabber' else str
    peer = normalize(ids[0])
    if peer == account or len(peer) > 512 or not re.fullmatch(PATTERNS[platform], peer):
        return None
    if any(normalize(value) == peer for other, values in owners.items() if other != uid
           for value in values if isinstance(value, str)):
        return None
    if platform == 'jabber' and (peer not in {j.lower() for j in settings['allowed_recipients']}
                                 or peer.split('@')[-1] in settings.get('muc_domains', [])):
        return None
    return peer


def queue(uid, suggestions, session):
    from .channels import service_key, trusted

    text = 'Welcome to Jarvis. Sign in to get started: ' + cfg.public_url + '/'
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
        peer = destination(platform, settings, uid, session)
        if not peer:
            continue
        db.onboarding_outbox.insert_one(dict(
            _id=uuid4().hex, service=key, uid=uid, **scope(), state='queued',
            configuration=hashlib.sha256(entry['settings']).hexdigest(),
            created=now(), expires=now() + timedelta(minutes=10),
            recipient=encrypt(peer), body=encrypt(text)), session=session)
        queued.append(platform)
    return queued


def valid(job, platform, session):
    from .channels import trusted

    entry = db.channel_services.find_one({'_id': job['service']}, session=session)
    if not entry or hashlib.sha256(entry['settings']).hexdigest() != job['configuration']:
        return False
    settings = decrypt(entry['settings'])
    person = db.people.find_one({'_id': job['uid'], **scope(), 'expires': {'$gt': now()}},
                                {'_id': 1}, session=session)
    return (job['issuer'] == cfg.oidc_issuer and job['org'] == cfg.org_id and person
            and settings.get('enabled') and trusted(platform, settings)
            and destination(platform, settings, job['uid'], session) == decrypt(job['recipient']))


def prepare(job, platform, policy, routes, channel, session):
    from .channels import bind, lookup

    if not valid(job, platform, session):
        return False
    peer = decrypt(job['recipient'])
    route = routes.get(peer)
    if route and route['uid'] != job['uid']:
        return False
    # Validate the native channel even for first-time invitees. Never replace
    # an existing personal conversation with the welcome conversation.
    previous = lookup(platform, policy, channel, peer, None, session)
    if route and not previous:
        bind(policy, channel, peer, route, session, onboarding=True)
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
    from .channels import refresh, service_key
    from .jabber import submit

    def take(session):
        job = db.onboarding_outbox.find_one_and_delete(
            {**scope(), 'service': service_key('jabber'), 'state': 'queued', 'expires': {'$gt': now()}},
            sort=[('created', 1)], session=session)
        if not job:
            return None
        _, policy, routes = refresh('jabber', session)
        peer = decrypt(job['recipient'])
        if prepare(job, 'jabber', policy, routes, peer, session):
            return dict(recipient=peer, text=decrypt(job['body']), thread='onboarding')
        return None

    while not stop.is_set():
        try:
            with mongo.start_session() as session:
                args = session.with_transaction(take)
            if args:
                # Consume before the external write. Never repeat an uncertain send.
                submit(args, prepared=True)
                continue
        except Exception:
            events.add(1, {'operation': 'jabber_invitation_unconfirmed'})
        stop.wait(2)
