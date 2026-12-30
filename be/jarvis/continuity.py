"""Preserve direct streams across edits without trusting a reused native ID."""
from uuid import uuid4

from fastapi import HTTPException

from .core import cfg, db, decrypt, digest, encrypt
from .identity import bound, policy_namespace, directory_email


def remember(policy, channel, peer, message_id=None):
    return encrypt(dict(channel_id=channel, recipient=peer, message_id=message_id,
                        policy=policy))


def edit(row, activation, session):
    # No connector traffic on save. Keep the last proven origin even when
    # the administrator edits the service twice before another message.
    key = row['_id']
    policy = decrypt(row['policy'])
    peers = decrypt(row['identities']).get('peers', {}) if row.get('identities') else {}
    for link in db.dm_channels.find({'config_id': key}, session=session):
        target = decrypt(link['target'])
        uid = target['uid']
        selected = db.users.find_one({'_id': uid, 'org_id': cfg.org_id, 'primary_connection': key},
                                     {'primary_peer': 1, 'primary_version': 1}, session=session)
        origin = link.get('origin')
        if not origin:
            # Earlier releases only retained an opaque channel digest. Recover
            # the locator from existing evidence or the next verified DM.
            matches = [peer for peer, entry in peers.items()
                       if entry['uid'] == uid and digest(peer) == link['sender']]
            peer = matches[0] if len(matches) == 1 else None
            if selected and selected.get('primary_peer'):
                candidate = decrypt(selected['primary_peer'])
                if digest(candidate) == link['sender']:
                    peer = candidate
            offset = db.dm_offsets.find_one({'_id': link['_id']}, session=session)
            channel = decrypt(offset['channel']) if offset and offset.get('channel') else None
            if policy['platform'] == 'jabber':
                channel = peer
            origin = remember(policy, channel, peer)
        evidence = dict(uid=uid, activation=activation, state='dormant')
        if selected:
            evidence['primary_version'] = selected['primary_version']
        db.dm_channels.update_one({'_id': link['_id']}, {'$set': {
            'origin': origin, 'verification': evidence}}, session=session)

    # Retire only work tied to the old service identity. Progress, owner
    # bindings, native conversations and completed dedup receipts survive.
    db.actions.delete_many({'org_id': cfg.org_id, 'configuration': key}, session=session)
    # A generated personal token stays pinned to the previous endpoint for
    # owner review and revocation. It cannot authorize a claim on the new site.
    db.mining.delete_many({'org': cfg.org_id, 'config_id': key, 'platform': 'mattermost',
                           'continuous': {'$ne': True}}, session=session)
    db.onboarding_outbox.delete_many({'org': cfg.org_id, 'service': key}, session=session)
    db.invited_rooms.update_many({'config_id': key}, {'$set': {'joined': False}}, session=session)
    db.channel_inbox.update_many({'org': cfg.org_id, 'config_id': key, 'reply': {'$exists': True}},
        {'$unset': {'reply': '', 'reply_ready': ''}}, session=session)
    # A previously claimed send can never be reissued. Unclaimed primary
    # answers can use the new account only after proving the DM.
    from .primary import save
    for item in db.channel_inbox.find({'org': cfg.org_id, 'private_jobs.config_id': key}, session=session):
        if 'ask_status' in item:
            save(item, [], session)
            continue
        jobs = []
        for job in item['private_jobs']:
            if job['config_id'] == key:
                if job['state'] != 'queued' or 'primary_version' not in job:
                    continue
                job['activation'] = activation
            jobs.append(job)
        save(item, jobs, session)


def direct_key(policy, channel, session):
    from .channels import channel_key
    current = channel_key(policy, channel)
    links = list(db.dm_channels.find({'config_id': policy['config_id'],
        '$or': [{'source_scope': current}, {'_id': current, 'source_scope': {'$exists': False}}]},
        {'_id': 1}, session=session).limit(2))
    if len(links) > 1:
        raise HTTPException(409, 'Ambiguous channel history')
    return links[0]['_id'] if links else current


def matches(link, origin, channel, peer):
    from .channels import channel_key
    return (digest(peer) == link['sender'] and origin.get('recipient') in (None, peer)
            and origin.get('channel_id') in (None, channel)
            and channel_key(origin['policy'], channel) == link.get('source_scope', link['_id']))


def restore(link, row, policy, channel, peer, session):
    from .channels import channel_key
    from .invited import service_scope
    key = channel_key(policy, channel)
    old = db.dm_channels.find_one({'_id': {'$ne': link['_id']}, 'config_id': row['_id'],
        '$or': [{'source_scope': key}, {'_id': key, 'source_scope': {'$exists': False}}]},
        {'_id': 1}, session=session)
    if old:
        raise HTTPException(409, 'Conflicting channel history')
    origin = decrypt(link['origin'])
    target = decrypt(link['target'])
    target['activation'] = row['since']
    changes = {'target': encrypt(target), 'source_scope': key,
               'origin': remember(policy, channel, peer, origin.get('message_id'))}
    db.dm_channels.update_one({'_id': link['_id'], 'verification': link['verification']},
        {'$set': changes, '$unset': {'verification': ''}}, session=session)
    if policy['platform'] == 'teams':
        db.dm_offsets.update_one({'_id': link['_id']}, {'$set': {
            'scope': service_scope(policy), 'activation': row['since'], 'channel': encrypt(channel)}}, session=session)


def inbound(row, policy, data, uid, email, session):
    # Normal channel discovery alone is insufficient. An accepted native DM
    # supplies current two-party membership, verified sender and email.
    from .channels import mapped
    links = list(db.dm_channels.find({'config_id': row['_id'], 'verification.uid': uid,
        'verification.activation': row['since'], 'sender': digest(data.sender)}, session=session))
    matching = [link for link in links if matches(link, decrypt(link['origin']), data.channel_id, data.sender)]
    if policy['platform'] == 'telegram':
        # A private chat ID identifies the user and is reused across bots.
        matching = [link for link in matching if decrypt(link['origin'])['policy'] == policy]
    if not matching:
        return
    if len(matching) != 1 or not mapped(row, {uid: email}).get(data.sender):
        raise HTTPException(409, 'Refresh direct identity')
    link = matching[0]
    target = decrypt(link['target'])
    namespace = policy_namespace(policy)
    if target['uid'] != uid or not bound(uid, namespace, data.sender, session):
        raise HTTPException(403, 'Channel identity changed')
    restore(link, row, policy, data.channel_id, data.sender, session)


def verification(item, job, row, policy, uid, email, session):
    from .primary import fail
    if 'primary_version' not in job:
        return None
    if policy['platform'] == 'telegram':
        # Only a newly linked private stream for this exact bot is eligible.
        # Old bot conversations never transfer through a verification claim.
        return None
    links = list(db.dm_channels.find({'config_id': row['_id'], 'verification.uid': uid,
        'verification.activation': row['since']},
        session=session).limit(2))
    if not links:
        return None
    if len(links) != 1:
        fail(item, 'ambiguous_existing_dm', session, job)
        return False
    link = links[0]
    origin = decrypt(link['origin'])
    peer = origin.get('recipient')
    if not peer:
        from .channels import mapped
        current = [p for p, identity in mapped(row, {uid: email}).items()
                   if identity['uid'] == uid and digest(p) == link['sender']]
        peer = current[0] if len(current) == 1 else None
    if not peer or digest(peer) != link['sender'] or peer == policy['account']:
        fail(item, 'missing_existing_peer', session, job)
        return False
    # The verification consumes its own nonce and carries no answer text.
    # A successful result creates a different claim for one actual send.
    job.update(id='v' + uuid4().hex, state='claimed', revision=row['revision'])
    db.channel_inbox.update_one({'_id': item['_id']}, {'$set': {'private_jobs': item['private_jobs']}},
                                session=session)
    return dict(kind='verify', id=job['id'], channel_id=origin.get('channel_id'),
                recipient=peer, email=email, message_id=origin.get('message_id'))


def verified(item, job, row, channel, session):
    from .channels import mapped
    from .primary import fail, save
    uid = item['private_uid']
    email = directory_email(uid, session)
    policy = decrypt(row['policy'])
    selected = db.users.find_one({'_id': uid, 'org_id': cfg.org_id, 'primary_connection': row['_id'],
        'primary_version': job['primary_version']}, {'_id': 1}, session=session)
    if not selected or not email or row['since'] != job['activation']:
        fail(item, 'stale_verification', session, job)
        return
    links = list(db.dm_channels.find({'config_id': row['_id'], 'verification.uid': uid,
        'verification.activation': row['since']},
        session=session).limit(2))
    if not links:
        # A concurrent verified inbound message or another read-only job
        # may already have restored the stream. Only use an exact match.
        active = list(db.dm_channels.find({'config_id': row['_id'], 'verification': {'$exists': False},
            'origin': {'$exists': True}}, session=session))
        proven = [link for link in active if decrypt(link['target'])['uid'] == uid
                  and decrypt(link['target']).get('activation') == row['since']
                  and (not channel or decrypt(link['origin']).get('channel_id') == channel)]
        if len(proven) == 1:
            job.update(id=uuid4().hex, state='queued')
            job.pop('revision', None)
            save(item, item['private_jobs'], session)
            return
    if len(links) != 1:
        fail(item, 'ambiguous_existing_dm', session, job)
        return
    link = links[0]
    origin = decrypt(link['origin'])
    channel = channel or origin.get('channel_id')
    peers = [peer for peer, identity in mapped(row, {uid: email}).items()
             if identity['uid'] == uid and digest(peer) == link['sender']]
    namespace = policy_namespace(policy)
    if (not channel or len(peers) != 1 or not matches(link, origin, channel, peers[0])
            or not bound(uid, namespace, peers[0], session)):
        fail(item, 'unverified_existing_dm', session, job)
        return
    restore(link, row, policy, channel, peers[0], session)
    job.update(id=uuid4().hex, state='queued')
    job.pop('revision', None)
    save(item, item['private_jobs'], session)


def pinned_channel(item, job, row, policy, peer, session):
    """Return a proven DM, or require a read-only lookup for a legacy link."""
    from .channels import channel_key
    from .primary import BindingConflict

    if 'primary_version' not in job:
        return None
    uid = item['private_uid']
    links = []
    for link in db.dm_channels.find({'config_id': row['_id']}, session=session):
        target = decrypt(link['target'])
        if target['uid'] != uid or link.get('verification'):
            continue
        if target.get('activation', row['since']) != row['since']:
            continue
        if (not peer or digest(peer) != link['sender']
                or target.get('owner') not in (None, decrypt(item['private_body'])['owner'])):
            raise BindingConflict
        links.append(link)
    if not links:
        return None
    if len(links) != 1:
        raise BindingConflict
    link = links[0]
    if link.get('origin'):
        origin = decrypt(link['origin'])
        channel = origin.get('channel_id')
        if (not channel or not matches(link, origin, channel, peer)
                or channel_key(policy, channel) != link.get('source_scope', link['_id'])):
            raise BindingConflict
        return channel
    # A digest alone cannot identify a send target. Resolve it using the
    # existing verification contract before exposing any answer text.
    offset = db.dm_offsets.find_one({'_id': link['_id']}, {'channel': 1}, session=session)
    channel = decrypt(offset['channel']) if offset and offset.get('channel') else None
    if policy['platform'] == 'jabber':
        channel = peer
    db.dm_channels.update_one({'_id': link['_id']}, {'$set': {
        'origin': remember(policy, channel, peer),
        'verification': dict(uid=uid, activation=row['since'], state='dormant',
                             primary_version=job['primary_version'])}}, session=session)
    return verification(item, job, row, policy, uid, directory_email(uid, session), session)
