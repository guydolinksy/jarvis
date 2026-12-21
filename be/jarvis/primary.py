"""Private delivery for each eligible group member, including the sender."""
import logging
from uuid import uuid4

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import continuity
from .auth import current
from .core import cfg, db, decrypt, digest, encrypt, mongo, now
from .enrollment import active_account
from .identity import bound, connector_namespace, directory_email

logger = logging.getLogger(__name__)
router = APIRouter()


class Selection(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    config_id: str = Field(pattern='^[a-f0-9]{32}$')


def user_key(uid):
    return {'_id': uid, 'org_id': cfg.org_id}


def allowed(platform, settings, email, peer):
    if platform == 'teams':
        return email != settings['username'] and email in settings['allowed_recipients']
    if platform == 'jabber':
        allowed_jids = {jid.lower() for jid in settings['allowed_recipients']}
        return bool(allowed_jids) and (peer is None or peer.lower() in allowed_jids)
    return True


def activate(uid, email, sender, row, policy, session):
    key = row['_id']
    if db.users.find_one({**user_key(uid), 'primary_connection': {'$ne': None}}, {'_id': 1}, session=session):
        return
    entry = db.channel_services.find_one({'_id': key, 'org': cfg.org_id}, session=session)
    if entry and allowed(policy['platform'], decrypt(entry['settings']), email, sender):
        select(uid, key, session, automatic=True, peer=sender)


def connections(uid, email, session, *, selected=None):
    from .channels import connector_name, connector_token, scope, trusted

    query = {'org': cfg.org_id, 'platform': {'$in': cfg.connectors_enabled}}
    for service in db.channel_services.find(query, session=session):
        platform, key = service['platform'], service['_id']
        settings = decrypt(service['settings'])
        if not connector_token(platform) or not trusted(platform, settings):
            continue
        row = db.channel_routes.find_one({'_id': key, 'org': cfg.org_id, 'platform': platform},
                                         {'since': 1, 'policy': 1, 'identities': 1, 'identities_until': 1}, session=session)
        if not row:
            continue
        policy = decrypt(row['policy'])
        if (policy['config_id'] != key or policy['platform'] != platform
                or scope(platform, settings) != (policy['instance'], policy['account'])):
            continue
        try:
            peer = recipient(uid, email, row, policy, session)
        except BindingConflict:
            # A pending edit can use the previous encrypted peer only for a
            # read-only verification job, never to authorize a new send.
            pending = db.dm_channels.find_one({'config_id': key, 'verification.uid': uid,
                'verification.activation': row['since']}, {'origin': 1, 'verification': 1}, session=session)
            choice = db.users.find_one({**user_key(uid), 'primary_connection': key},
                                       {'primary_version': 1}, session=session)
            if not pending or not choice:
                if key == selected:
                    raise
                continue
            peer = decrypt(pending['origin']).get('recipient')
        if allowed(platform, settings, email, peer):
            yield dict(config_id=key, name=connector_name(service), platform=platform), row['since'], peer


def select(uid, config_id, session, *, automatic=False, peer=None):
    key = user_key(uid)
    if automatic:
        key['primary_connection'] = None
    change = {'$set': {'primary_connection': config_id, 'primary_version': uuid4().hex}}
    if peer:
        change['$set']['primary_peer'] = encrypt(peer)
    else:
        change['$unset'] = {'primary_peer': ''}
    changed = db.users.update_one(key, change, session=session)
    if changed.matched_count:
        # Re-evaluate only unclaimed single-destination jobs. A fallback fanout
        # already in progress has a frozen set and must not repeat any send.
        db.channel_inbox.update_many({'org': cfg.org_id, 'private_uid': uid,
            'private_jobs': {'$elemMatch': {'state': 'queued', 'primary_version': {'$exists': True}}}},
            {'$unset': {'private_jobs': ''}}, session=session)
    return bool(changed.matched_count)


def settings(user, config_id=None):
    def read(session):
        uid = user['id']
        record = db.users.find_one(user_key(uid), {'primary_connection': 1}, session=session)
        if not record:
            raise HTTPException(401, 'Account unavailable')
        choices = list(connections(uid, user['email'].strip().casefold(), session))
        options = [option for option, _, _ in choices]
        available = {option['config_id']: peer for option, _, peer in choices}
        selected = record.get('primary_connection')
        if config_id is not None:
            if config_id not in available:
                raise HTTPException(409, 'Connection unavailable')
            select(uid, config_id, session, peer=available[config_id])
            selected = config_id
        return dict(primary=selected if selected in available else None,
                    connections=sorted(options, key=lambda c: (c['platform'], c['name'], c['config_id'])))
    with mongo.start_session() as session:
        return session.with_transaction(read)


@router.get('/settings/primary-connection')
def get_primary(user=Depends(current)):
    return settings(user)


@router.put('/settings/primary-connection')
def put_primary(data: Selection, user=Depends(current)):
    return settings(user, data.config_id)


def stage(item, route, text):
    # Only new events explicitly classified at intake can create private sends.
    if not route or not text or 'event' not in item or 'interactive' not in item:
        return {}
    return dict(private_uid=route['uid'], private_ready=now(),
                private_body=encrypt(dict(owner=route['owner'], text=text)))


def direct_claim(item, reply, row, session):
    # The connector consumes this permission before posting. Keep encrypted
    # fallback data only for a matching user selection and exact generation.
    uid = reply['uid']
    selected = db.users.find_one({**user_key(uid), 'primary_connection': row['_id']},
                                 {'primary_version': 1}, session=session)
    job = dict(id=item['_id'], config_id=row['_id'], state='claimed',
               activation=row['since'], revision=row['revision'])
    body = dict(owner=reply['owner'], sender=reply['origin']['sender'])
    if selected:
        job['primary_version'] = selected['primary_version']
        body['text'] = reply['origin']['text']
    db.channel_inbox.update_one({'_id': item['_id']}, {'$set': {
        'private_uid': uid, 'private_ready': now(), 'private_jobs': [job],
        'private_body': encrypt(body)}}, session=session)


def authorized(item, session):
    from .channels import eligible
    from .invited import target

    source = db.channel_routes.find_one({'org': cfg.org_id, '_id': item['config_id'],
                                         'platform': item['platform']}, session=session)
    uid = item['private_uid']
    if 'event' not in item:
        # A direct fallback is possible only after definitive failure of the
        # original primary DM. Verify the same binding without requiring the
        # deleted channel to be discoverable again.
        body = decrypt(item['private_body'])
        link = db.dm_channels.find_one({'_id': item['channel'], 'config_id': item['config_id'],
            'cid': item['cid'], 'epoch': item['epoch'], 'sender': digest(body['sender'])}, session=session)
        if not source or not link or link.get('verification') or not body.get('text'):
            return None
        target_user = decrypt(link['target'])
        policy = decrypt(source['policy'])
        namespace = connector_namespace(item['platform'], policy['instance'], item['config_id'])
        if (target_user['uid'] != uid or target_user.get('owner') not in (None, body['owner'])
                or not bound(uid, namespace, body['sender'], session)):
            return None
        account, email = active_account(uid, session)
        return email if account and account['owner'] == body['owner'] else None
    route = target(item, source, eligible, session=session)
    if (not route or route['uid'] != uid or item['_id'] != digest(item['event'], uid)
            or route['owner'] != decrypt(item['private_body'])['owner']):
        return None
    account, email = active_account(uid, session)
    return email if account and account['owner'] == route['owner'] else None


def save(item, jobs, session):
    change = {'$set': {'private_jobs': jobs}} if jobs else {
        '$unset': {'private_jobs': '', 'private_uid': '', 'private_ready': '', 'private_body': ''}}
    db.channel_inbox.update_one({'_id': item['_id'], 'org': cfg.org_id}, change, session=session)


def fail(item, reason, session, job=None):
    # Fail only this destination. Other queued destinations and consumed
    # claims retain their exact state and can neither block nor replay.
    logger.error('Private reply failed receipt=%s job=%s reason=%s',
                 item['_id'], job['id'] if job else '-', reason)
    remaining = [other for other in item.get('private_jobs', []) if job and other != job]
    save(item, remaining, session)


def schedule(item, session, *, exclude=None):
    email = authorized(item, session)
    record = db.users.find_one(user_key(item['private_uid']),
        {'primary_connection': 1, 'primary_version': 1}, session=session) if email else None
    if not record:
        fail(item, 'source_not_authorized', session)
        return
    selected = record.get('primary_connection')
    try:
        destinations = {entry['config_id']: activation for entry, activation, _ in
                        connections(item['private_uid'], email, session, selected=selected)}
    except BindingConflict:
        # A disputed identity cannot authorize a switch to other services.
        fail(item, 'binding_conflict', session)
        return
    if selected and selected not in destinations:
        # Lack of current evidence cannot authorize another destination.
        service = db.channel_services.find_one({'org': cfg.org_id, '_id': selected}, session=session)
        if service and service['platform'] in cfg.connectors_enabled and selected != exclude:
            fail(item, 'primary_unavailable', session)
            return
        db.users.update_one({**user_key(item['private_uid']), 'primary_version': record['primary_version']},
            {'$unset': {'primary_connection': '', 'primary_version': '', 'primary_peer': ''}}, session=session)
        selected = None
    jobs = []
    for key, activation in destinations.items():
        if key == exclude or selected and key != selected:
            continue
        job = dict(id=uuid4().hex, config_id=key, activation=activation, state='queued')
        if selected:
            job['primary_version'] = record['primary_version']
        jobs.append(job)
    if not jobs:
        fail(item, 'no_authorized_destination', session)
        return
    save(item, jobs, session)


def expand(session):
    item = db.channel_inbox.find_one({'org': cfg.org_id, 'private_ready': {'$exists': True},
        'private_jobs': {'$exists': False}}, sort=[('private_ready', 1)], session=session)
    if not item:
        return False
    try:
        schedule(item, session)
    except (BindingConflict, InvalidToken, ValueError, KeyError, TypeError, HTTPException):
        fail(item, 'invalid_delivery_evidence', session)
    return True


class BindingConflict(Exception):
    pass


def recipient(uid, email, row, policy, session):
    from .channels import mapped

    namespace = connector_namespace(policy['platform'], policy['instance'], policy['config_id'])
    matches = [peer for peer, identity in mapped(row, {uid: email}).items() if identity['uid'] == uid]
    if matches:
        peer = matches[0]
        if len(matches) != 1 or peer == policy['account'] or not bound(uid, namespace, peer, session):
            raise BindingConflict
        return peer
    # Email-only resolution is safe only when no conflicting account could
    # replace a pinned peer. A stale snapshot can constrain, never authorize.
    slot = db.identity_bindings.find_one({'_id': digest('internal', cfg.org_id, namespace, uid)},
                                         session=session)
    if slot:
        selected = db.users.find_one({**user_key(uid), 'primary_connection': row['_id']},
                                     {'primary_peer': 1}, session=session)
        if selected and selected.get('primary_peer'):
            pinned = decrypt(selected['primary_peer'])
            if pinned == policy['account'] or not bound(uid, namespace, pinned, session):
                raise BindingConflict
            return pinned
        snapshot = decrypt(row['identities']) if row.get('identities') else {}
        peers = [peer for peer, identity in snapshot.get('peers', {}).items()
                 if identity['uid'] == uid and identity['email'] == email
                 and bound(uid, namespace, peer, session)]
        if len(peers) != 1 or peers[0] == policy['account']:
            raise BindingConflict
        return peers[0]
    return None


def claim(row, policy, settings, session):
    key = row['_id']
    item = db.channel_inbox.find_one({'org': cfg.org_id,
        'private_jobs': {'$elemMatch': {'config_id': key, 'state': 'queued'}}},
        sort=[('private_ready', 1)], session=session)
    if not item:
        return None
    jobs = item['private_jobs']
    job = next(job for job in jobs if job['config_id'] == key)
    try:
        return claim_destination(item, job, row, policy, settings, session)
    except (BindingConflict, InvalidToken, ValueError, KeyError, TypeError, HTTPException):
        fail(item, 'invalid_delivery_evidence', session, job)
        return None


def claim_destination(item, job, row, policy, settings, session):
    key = row['_id']
    email = authorized(item, session)
    uid = item['private_uid']
    if not email:
        fail(item, 'source_not_authorized', session)
        return None
    if 'primary_version' in job and not db.users.find_one(
            {**user_key(uid), 'primary_connection': key, 'primary_version': job['primary_version']},
            {'_id': 1}, session=session):
        schedule(item, session)
        return None
    if job['activation'] != row['since']:
        fail(item, 'service_replaced', session, job)
        return None
    check = continuity.verification(item, job, row, policy, uid, email, session)
    if check is not None:
        return check or None
    try:
        peer = recipient(uid, email, row, policy, session)
    except BindingConflict:
        # An ambiguous binding is not a definitive delivery failure.
        fail(item, 'binding_conflict', session, job)
        return None
    if not allowed(policy['platform'], settings, email, peer):
        if 'primary_version' in job:
            schedule(item, session, exclude=key)
        else:
            fail(item, 'recipient_not_allowed', session, job)
        return None
    channel = continuity.pinned_channel(item, job, row, policy, peer, session)
    if isinstance(channel, dict) or channel is False:
        return channel or None
    job.update(state='claimed', revision=row['revision'])
    save(item, item['private_jobs'], session)
    body = decrypt(item['private_body'])
    claim = dict(kind='private', id=job['id'], recipient=peer, email=email, text=body['text'])
    if channel:
        claim['channel_id'] = channel
        body['pinned_claim'] = job['id']
        db.channel_inbox.update_one({'_id': item['_id']},
            {'$set': {'private_body': encrypt(body)}}, session=session)
    return claim


def result(config_id, job_id, revision, status, session, channel_id=None, reason=None):
    match = dict(config_id=config_id, id=job_id, revision=revision, state='claimed')
    item = db.channel_inbox.find_one({'org': cfg.org_id, 'private_jobs': {'$elemMatch': match}},
                                     session=session)
    if not item:
        raise HTTPException(409, 'Unknown or consumed private reply')
    job = next(job for job in item['private_jobs'] if job['id'] == job_id)
    if job_id.startswith('v') and status == 'success':
        row = db.channel_routes.find_one({'_id': config_id, 'org': cfg.org_id, 'revision': revision}, session=session)
        if not row:
            raise HTTPException(409, 'Stale verification')
        continuity.verified(item, job, row, channel_id, session)
        return
    if 'primary_version' in job and status == 'unreachable':
        logger.warning('Primary unreachable receipt=%s job=%s', item['_id'], job_id)
        cleared = db.users.update_one({**user_key(item['private_uid']), 'primary_connection': config_id,
            'primary_version': job['primary_version']},
            {'$unset': {'primary_connection': '', 'primary_version': '', 'primary_peer': ''}}, session=session)
        if cleared.matched_count:
            # A missing historical chat does not imply a missing account.
            # Default delivery can resolve a new DM on the edited service.
            pinned = (job_id.startswith('v') or job_id == item['_id']
                      or decrypt(item['private_body']).get('pinned_claim') == job_id)
            exclude = None if pinned and reason == 'chat_not_found' else config_id
            schedule(item, session, exclude=exclude)
            # Already queued replies for this exact selection also need a
            # live destination. Never revisit a claimed sibling.
            for queued in db.channel_inbox.find({'org': cfg.org_id, 'private_uid': item['private_uid'],
                    'private_jobs': {'$elemMatch': {'state': 'queued', 'config_id': config_id,
                                      'primary_version': job['primary_version']}}}, session=session):
                schedule(queued, session, exclude=exclude)
            return
    if status != 'success':
        fail(item, status, session, job)
        return
    save(item, [other for other in item['private_jobs'] if other != job], session)


def remove(config_id, session):
    """Invalidate a removed service identity without replaying consumed jobs."""
    db.users.update_many({'org_id': cfg.org_id, 'primary_connection': config_id},
        {'$unset': {'primary_connection': '', 'primary_version': '', 'primary_peer': ''}}, session=session)
    for item in db.channel_inbox.find({'org': cfg.org_id, 'private_jobs.config_id': config_id}, session=session):
        jobs = item['private_jobs']
        removed = next(job for job in jobs if job['config_id'] == config_id)
        if removed['state'] == 'queued' and 'primary_version' in removed:
            schedule(item, session, exclude=config_id)
        else:
            fail(item, 'service_removed', session, removed)


def refresh_allowlist(row, policy, settings, session):
    # A revoked allowlist grant is definitive. Do not wait for a connector
    # to pick a queued job before removing a now-ineligible preference.
    key = row['_id']
    for user in db.users.find({'org_id': cfg.org_id, 'primary_connection': key},
                              {'primary_version': 1}, session=session):
        uid = user['_id']
        email = directory_email(uid, session)
        if not email:
            continue
        try:
            peer = recipient(uid, email, row, policy, session)
        except BindingConflict:
            continue
        if allowed(policy['platform'], settings, email, peer):
            continue
        db.users.update_one({**user_key(uid), 'primary_version': user['primary_version']},
            {'$unset': {'primary_connection': '', 'primary_version': '', 'primary_peer': ''}}, session=session)
        for item in db.channel_inbox.find({'org': cfg.org_id, 'private_uid': uid,
                'private_jobs': {'$elemMatch': {'state': 'queued', 'config_id': key,
                                   'primary_version': user['primary_version']}}}, session=session):
            schedule(item, session, exclude=key)
