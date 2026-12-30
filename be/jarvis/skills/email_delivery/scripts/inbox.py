"""Service mailbox checkpoints and verified, owner-bound email turns."""
from datetime import timedelta
import hashlib
import secrets
from typing import Annotated
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ReturnDocument

from jarvis import intervals
from jarvis.connector_secrets import publish
from jarvis.core import cfg, db, decrypt, digest, encrypt, mongo, now
from jarvis.enrollment import active_account, activity
from jarvis_common.codec import ldap_uid


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Checkpoint(Strict):
    uidvalidity: int = Field(ge=1, le=0xffffffff)
    last_uid: int = Field(ge=0, le=0xffffffff)


MessageID = Annotated[str, Field(max_length=900, pattern=r'^<[^<>@\s]+@[^<>@\s]+>$')]


class Message(Strict):
    uid: int = Field(ge=1, le=0xffffffff)
    sender: str = Field(min_length=1, max_length=254)
    message_id: MessageID
    subject: str = Field(max_length=998)
    text: str = Field(min_length=1, max_length=50000)
    in_reply_to: MessageID | None
    references: list[MessageID] = Field(max_length=100)


class Page(Strict):
    lease: str
    checkpoint: Checkpoint
    messages: list[Message] = Field(max_length=20)


def claim():
    from jarvis.mail import authserv

    def take(session):
        invalid = None
        stamp = now()
        query = dict(org=cfg.org_id, platform='email')
        for site in db.channel_services.find(query, session=session).sort('inbox.checked', 1):
            state = site.get('inbox', {})
            if state.get('until', stamp) > stamp:
                continue
            try:
                seconds = intervals.settings('email', site)['poll_interval_seconds']
                settings = decrypt(site['settings'])
                trusted = authserv(settings)
            except intervals.ContractError as error:
                invalid = error
                continue
            if 'checked' in state and state['checked'] + timedelta(seconds=seconds) > stamp:
                continue
            config = {k: settings[k] for k in ('imap_host', 'imap_port', 'username')}
            config['trusted_authserv_id'] = trusted
            lease, key = secrets.token_urlsafe(32), site['_id']
            uid = digest(cfg.org_id, 'email-service', key, site['identity'])
            state.update(lease=digest(lease), until=stamp + timedelta(minutes=5))
            db.channel_services.update_one({**query, '_id': key}, {'$set': {'inbox': state}}, session=session)
            grant = publish('email', uid, dict(job_id=key, credentials=dict(password=settings['password'])), session)
            return dict(job_id=key, lease=lease, credential_id=grant, user_id=uid, config_id=key,
                        config=config, checkpoint=state.get('checkpoint'))
        if invalid:
            raise invalid
    with mongo.start_session() as session:
        return session.with_transaction(take)


def page(key, data):
    def accept(session):
        selector = {'org': cfg.org_id, 'platform': 'email', '_id': key,
                    'inbox.lease': digest(data.lease), 'inbox.until': {'$gt': now()}}
        site = db.channel_services.find_one(selector, session=session)
        if not site:
            raise HTTPException(409, 'Invalid inbox lease')
        previous = site['inbox'].get('checkpoint')
        cursor = data.checkpoint
        if not previous or previous['uidvalidity'] != cursor.uidvalidity:
            if data.messages:
                raise HTTPException(409, 'Expected an empty inbox baseline')
        else:
            last = previous['last_uid']
            if cursor.last_uid < last:
                raise HTTPException(409, 'Inbox checkpoint regressed')
            username = decrypt(site['settings'])['username']
            for msg in data.messages:
                if not last < msg.uid <= cursor.last_uid:
                    raise HTTPException(409, 'Invalid inbox order')
                last = msg.uid
                receive(site, username, msg, session)
        state = dict(checked=now(), checkpoint=cursor.model_dump())
        if not db.channel_services.update_one(selector, {'$set': {'inbox': state}}, session=session).matched_count:
            raise HTTPException(409, 'Inbox lease lost')
    with mongo.start_session() as session:
        session.with_transaction(accept)


def revision(site):
    return hashlib.sha256(site['settings']).hexdigest()


def receive(site, username, msg, session, graph=None):
    from jarvis.mail import mailbox

    try:
        sender = mailbox(msg.sender)
    except HTTPException:
        return
    # Do not let independently configured Jarvis mailboxes reply to each other.
    if (any(decrypt(row['settings'])['username'] == sender for row in db.channel_services.find(
            {'org': cfg.org_id, 'platform': 'email'}, {'settings': 1}, session=session))
            or any(decrypt(row['mailbox']) == sender for row in db.scrapers.find(
                {'org': cfg.org_id, 'service': True}, {'mailbox': 1}, session=session))):
        return
    if (sender != msg.sender or sender == username or not msg.text.strip()
            or (msg.subject and not msg.subject.isprintable())):
        return
    uid = ldap_uid(cfg.org_id, sender)
    account, email = active_account(uid, session)
    if (not account or email != sender or not db.enrollments.find_one(
            {'org': cfg.org_id, '_id': uid}, {'_id': 1}, session=session)):
        return
    key, platform = site['_id'], site['platform']
    receipt = digest('service-mail', cfg.org_id, key, msg.message_id)
    if db.channel_inbox.find_one({'_id': receipt}, {'_id': 1}, session=session):
        return
    epoch = revision(site)
    root = next(iter(msg.references), msg.in_reply_to or msg.message_id)
    channel = digest('mail-thread', cfg.org_id, key, uid, account['owner'], username, root, graph and graph['binding'])
    route = dict(uid=uid, owner=account['owner'], email=email, mailbox=username)
    if graph:
        route.update(account=graph['account'], binding=graph['binding'])
    link = db.dm_channels.find_one({'_id': channel}, session=session)
    if not link:
        link = dict(_id=channel, config_id=key, sender=digest(uid), epoch=uuid4().hex,
                    channel_type='D', source_scope=platform, cid=str(uuid4()),
                    target=encrypt(route), awaiting_first=True)
        db.dm_channels.insert_one(link, session=session)
    elif decrypt(link['target']) != route:
        return
    seq = db.dm_sequences.find_one_and_update({'_id': link['cid']}, {'$inc': {'seq': 1}}, upsert=True,
                                            return_document=ReturnDocument.AFTER, session=session)
    refs = msg.references or ([msg.in_reply_to] if msg.in_reply_to else [])
    subject = msg.subject if msg.subject.lower().startswith('re:') else 'Re: ' + msg.subject
    thread = dict(in_reply_to=msg.message_id, references=[*refs, msg.message_id], subject=subject[:998])
    payload = dict(owner=account['owner'], sender=uid, message_id=msg.message_id, thread=thread,
                   text=msg.text, revision=epoch, graph=graph)
    stamp = now()
    db.channel_inbox.insert_one(dict(_id=receipt, org=cfg.org_id, platform=platform, config_id=key,
        private_uid=uid, channel=channel, epoch=link['epoch'], cid=link['cid'], sequence=seq['seq'],
        pending=True, interactive=True, created=stamp, due=stamp, payload=encrypt(payload)), session=session)
    activity(uid, session, stamp)


def target(item, payload, session=None):
    from jarvis.graph_accounts import selector
    uid, key = item['private_uid'], item['config_id']
    account, email = active_account(uid, session)
    site = db.channel_services.find_one({'_id': key, 'org': cfg.org_id, 'platform': item['platform']}, session=session)
    link = db.dm_channels.find_one({'_id': item['channel'], 'config_id': key, 'cid': item['cid'],
        'epoch': item['epoch'], 'sender': digest(uid), 'source_scope': item['platform']}, session=session)
    if (not link or not site or revision(site) != payload['revision'] or not account or not email
            or account['owner'] != payload['owner'] or payload['sender'] != uid
            or not db.enrollments.find_one({'org': cfg.org_id, '_id': uid}, session=session)):
        return None
    route = decrypt(link['target'])
    if (uid, email, account['owner']) != (route['uid'], route['email'], route['owner']):
        return None
    if item['platform'] == 'graph':
        grant = db.scrapers.find_one({**selector(key), 'binding': route['binding'], 'account': route['account'],
            'blocked': {'$exists': False}, 'allow_send': True}, session=session)
        if not grant or decrypt(grant['mailbox']) != route['mailbox']:
            return None
    elif 'email' not in cfg.connectors_enabled or decrypt(site['settings'])['username'] != route['mailbox']:
        return None
    return route


def finish(item, payload, route, answer, lease):
    from jarvis import onboarding_actions

    def commit(session):
        if 'sender' in payload:
            valid = target(item, payload, session)
        else:
            valid = onboarding_actions.email_target(item, payload, session)
        if not valid or valid != route:
            from jarvis.turn_response import TurnFailed
            raise TurnFailed('mail_binding_changed')
        if not db.channel_inbox.update_one({**lease, 'pending': True}, {
                '$set': {'pending': False, 'delivered': now()}, '$unset': {'payload': '', 'lease': ''}},
                session=session).matched_count:
            return
        uid = route['uid']
        graph = payload.get('graph')
        body = dict(text=answer, skills=[], thread=payload['thread'], reply_owner=route['owner'])
        if graph:
            body.update(graph=graph, account=graph['account'], authorization=None)
        db.onboarding_outbox.insert_one(dict(_id=item['_id'], org=cfg.org_id, service=item['config_id'],
            uid=uid, contact=True, configuration=payload.get('revision', item['epoch']), created=now(),
            email=encrypt(valid['email']), body=encrypt(body),
            state='graph_queued' if graph else 'queued'), session=session)
    with mongo.start_session() as session:
        session.with_transaction(commit)
