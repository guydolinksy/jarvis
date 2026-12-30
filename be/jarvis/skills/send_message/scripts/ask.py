"""Forward one quoted proposal to an existing verified primary DM."""
from datetime import timedelta
import json
import re

from pymongo import ReturnDocument

from jarvis import contact, primary, restrictions
from jarvis.core import cfg, db, decrypt, digest, encrypt, mongo, now


def route(uid, owner, email, user, session):
    key = user.get('primary_connection')
    if not key or not user.get('primary_version'):
        return None
    matches = [(activation, peer) for entry, activation, peer in primary.connections(
        uid, email, session, selected=key) if entry['config_id'] == key]
    if len(matches) != 1:
        return None
    activation, peer = matches[0]
    if not peer or (user.get('primary_peer') and decrypt(user['primary_peer']) != peer):
        return None
    row = db.channel_routes.find_one({'org': cfg.org_id, '_id': key, 'since': activation}, session=session)
    if not row or db.dm_channels.find_one({'config_id': key, 'verification.uid': uid}, session=session):
        return None
    policy = decrypt(row['policy'])
    links = list(db.dm_channels.find({'config_id': key, 'sender': digest(peer), 'channel_type': 'D',
        'verification': {'$exists': False}}, session=session).limit(2))
    if len(links) != 1 or not links[0].get('origin'):
        return None
    link = links[0]
    channel = decrypt(link['origin']).get('channel_id')
    if not channel or not contact.verified_dm(uid, owner, email, row, policy, peer, channel, session):
        return None
    return dict(explicit=key, platform=policy['platform'], peer=peer, channel=channel, email=email, activation=activation,
                primary_version=user['primary_version'], link=link['_id'], epoch=link['epoch'])


def current(uid, body, session):
    user = db.users.find_one(primary.user_key(uid), session=session)
    destination = route(uid, body['owner'], body['email'], user, session) if user else None
    return (destination and all(body[k] == v for k, v in destination.items())
            and rules_digest(uid, session) == body['rules_digest'])


def rules_digest(uid, session):
    row = db.restrictions.find_one({'_id': uid, 'org': cfg.org_id}, session=session)
    if row:
        return digest(restrictions.Settings(rules=decrypt(row['rules'])).model_dump())


def quote(value):
    # Quote line breaks and markup so a proposed message cannot add routing fields.
    quoted = re.sub(r'(?<![\w.+-])@', r'\\u0040', json.dumps(value, ensure_ascii=False))
    return ''.join(char if char.isprintable() and char not in '<>`*_[]~'
                   else f'\\u{ord(char):04x}' if ord(char) <= 0xffff
                   else json.dumps(char)[1:-1] for char in quoted)


def fits(platform, text):
    # One intact private post. Avoid both truncation and multi-post splitting.
    if platform == 'telegram':
        return len(text.encode('utf-16-le')) <= 2 * 4096
    if platform == 'teams':
        return len(text.encode('utf-8')) <= 24000
    return len(text) <= {'slack': 40000, 'mattermost': 16000, 'jabber': 4000}[platform]


def forward(uid, owner, proof, request, settings, origin, message, in_primary):
    if not origin or not message:
        return 'drop'
    proposal = request.model_dump(by_alias=True, exclude={'context'})
    proposal.update(origin_conversation=origin, origin_message=message)
    receipt = digest('ask', cfg.org_id, uid, owner, proposal)
    sender = 'Me' if request.identity == 'me' else 'Assistant'
    text = (f'Do you approve sending this message?\nSender: {sender}\n'
            f'Destination: {quote(request.channel)}\nMessage: {quote(request.text)}\n\n'
            f'Service configuration: {request.connector}\nReviewed at: {request.at}\n'
            f'Origin conversation: {origin}\nOrigin message: {message}')
    expected = digest(settings.model_dump())

    def queue(session):
        body = dict(owner=owner, proof=proof, text=text, rules_digest=expected)
        access = contact.authorized(uid, body, session)
        if not access or rules_digest(uid, session) != expected:
            return 'drop'
        user = db.users.find_one_and_update(primary.user_key(uid), {'$inc': {'contact_sequence': 1}},
            projection={'primary_connection': 1, 'primary_version': 1, 'primary_peer': 1, 'contact_sequence': 1},
            return_document=ReturnDocument.AFTER, session=session)
        if not user:
            return 'drop'
        existing = db.channel_inbox.find_one({'_id': receipt, 'org': cfg.org_id, 'private_uid': uid},
                                              session=session)
        if existing:
            return existing['ask_status']
        def terminal(status):
            db.channel_inbox.insert_one(dict(_id=receipt, org=cfg.org_id, private_uid=uid,
                                             pending=False, ask_status=status), session=session)
            return status

        if in_primary:
            return terminal('primary')
        destination = route(uid, owner, access.email, user, session)
        if not destination:
            return terminal('drop')
        if not fits(destination['platform'], text):
            return terminal('too_long')
        body.update(destination)
        job = dict(id=receipt[:32], config_id=body['explicit'], state='queued',
                   activation=body['activation'], primary_version=body['primary_version'])
        stamp = now()
        db.channel_inbox.insert_one(dict(_id=receipt, org=cfg.org_id, private_uid=uid, pending=False,
            contact_sequence=user['contact_sequence'], private_ready=stamp, private_jobs=[job],
            ask_status='queued', ask_until=stamp + timedelta(minutes=5), private_body=encrypt(body)), session=session)
        return 'queued'

    with mongo.start_session() as session:
        return session.with_transaction(queue)
