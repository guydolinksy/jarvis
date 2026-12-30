"""Explicit Jarvis-to-owner messages use the existing private connector queue."""
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pymongo import ReturnDocument

from . import continuity, primary
from .core import cfg, db, decrypt, digest, encrypt, mongo, now
from .enrollment import active_account
from .identity import bound, policy_namespace


class Contact(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=4000)
    connector: str = Field(default='', max_length=64, description=(
        'Exact configuration ID or unique platform. Use email for the sole service mailbox '
        'or graph for Microsoft Graph, or an exact mailbox configuration ID.'))
    channel: str = Field(default='', max_length=512, description='Verified private DM ID. Omit for email.')


def authorized(uid, body, session):
    account, email = active_account(uid, session)
    if (not account or account['owner'] != body['owner']
            or not db.enrollments.find_one({'_id': uid, 'org': cfg.org_id}, {'_id': 1}, session=session)
            or not db.mcp_credentials.find_one({'_id': uid, 'org': cfg.org_id, 'owner': body['owner'],
                'digest': body['proof'], 'active': True}, {'_id': 1}, session=session)):
        return None
    return primary.AuthorizedRecipient(email)


def verified_dm(uid, owner, email, row, policy, peer, channel, session):
    if not peer or not bound(uid, policy_namespace(policy), peer, session):
        return False
    if policy['platform'] == 'telegram':
        if channel != peer:
            return False
        if email is None:
            policy = dict(policy, standalone=True)
    key = continuity.direct_key(policy, channel, session)
    link = db.dm_channels.find_one({'_id': key, 'config_id': row['_id'], 'sender': digest(peer),
        'channel_type': 'D', 'verification': {'$exists': False}, 'origin': {'$exists': True}}, session=session)
    if not link:
        return False
    target, origin = decrypt(link['target']), decrypt(link['origin'])
    return (target['uid'] == uid and target.get('owner') in (None, owner)
            and target.get('activation', row['since']) == row['since']
            and origin.get('channel_id') == channel and origin.get('recipient') == peer
            and continuity.matches(link, origin, channel, peer))


def explicit(uid, body, email, connector, channel, session):
    matches = []
    for entry, activation, peer in primary.connections(uid, email, session):
        key = entry['config_id']
        if connector and connector not in (key, entry['platform']):
            continue
        if db.dm_channels.find_one({'config_id': key, 'verification.uid': uid}, {'_id': 1}, session=session):
            continue
        if channel:
            row = db.channel_routes.find_one({'org': cfg.org_id, '_id': key, 'since': activation}, session=session)
            if not row or not verified_dm(uid, body['owner'], email, row, decrypt(row['policy']), peer, channel, session):
                continue
        matches.append((key, activation, peer))
    if len(matches) != 1:
        raise HTTPException(409, 'Choose one available owner connection and verified private channel.')
    key, activation, peer = matches[0]
    body.update(explicit=key, channel=channel, peer=peer, email=email)
    return dict(id=uuid4().hex, config_id=key, activation=activation, state='queued')


def email_service(connector, session):
    from . import graph_accounts, mail

    if connector == 'graph':
        sites = list(db.channel_services.find(graph_accounts.SITES, session=session).limit(2))
        if len(sites) != 1:
            raise HTTPException(409, 'Select one Microsoft Graph configuration ID.')
        return sites[0]
    if connector == 'email':
        rows = list(mail.sites(session).limit(2))
        if len(rows) != 1:
            raise HTTPException(409, 'Select one configured email service by configuration ID.')
        return rows[0]
    return db.channel_services.find_one({'org': cfg.org_id, 'platform': {'$in': ['email', 'graph']},
                                         '_id': connector}, session=session)


def send(uid, owner, proof, args):
    try:
        request = Contact.model_validate(args)
    except ValidationError:
        raise HTTPException(422, 'Specify text and optionally connector and channel only.') from None
    receipt = uuid4().hex

    def queue(session):
        body = dict(owner=owner, proof=proof, text=request.text)
        access = authorized(uid, body, session)
        if not access:
            raise HTTPException(403, 'Owner unavailable')
        user = db.users.find_one_and_update(primary.user_key(uid), {'$inc': {'contact_sequence': 1}},
            projection={'contact_sequence': 1}, return_document=ReturnDocument.AFTER, session=session)
        if not user:
            raise HTTPException(403, 'Owner unavailable')
        service = email_service(request.connector, session) if request.connector else None
        if service:
            from . import mail

            if 'channel' in request.model_fields_set:
                raise HTTPException(422, 'Omit channel for email contact.')
            if service['platform'] == 'graph' and access.email:
                from .graph_accounts import queue_message
                return queue_message(service, uid, mail.mailbox(access.email), request.text, session,
                                     dict(owner=owner, proof=proof))
            if 'email' not in cfg.connectors_enabled or not access.email:
                raise HTTPException(403, 'Owner email delivery unavailable.')
            job = mail.queue_contact(service, uid, mail.mailbox(access.email), request.text, session,
                                     authorization=dict(owner=owner, proof=proof))
            return {'status': 'queued', 'id': job}
        item = dict(_id=receipt, org=cfg.org_id, private_uid=uid, private_ready=now(),
                    contact_sequence=user['contact_sequence'], pending=False)
        if request.connector or request.channel:
            item['private_jobs'] = [explicit(uid, body, access.email, request.connector, request.channel, session)]
        item['private_body'] = encrypt(body)
        db.channel_inbox.insert_one(item, session=session)
        if 'private_jobs' not in item:
            primary.schedule(item, session)
            if not db.channel_inbox.find_one({'_id': receipt, 'private_jobs.0': {'$exists': True}},
                                             {'_id': 1}, session=session):
                raise HTTPException(409, 'No verified private destination available.')
        return {'status': 'queued', 'id': receipt}

    with mongo.start_session() as session:
        return session.with_transaction(queue)
