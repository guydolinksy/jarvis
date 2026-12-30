"""Single-use welcome actions. The invitation and selected reply commit together."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import timedelta
import hashlib
import re
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ReturnDocument

from jarvis_common.mongo import ChannelInbox

from .auth import current
from .core import cfg, db, decrypt, digest, encrypt, mongo, now
from .enrollment import active_account, activity
from .identity import bound, directory_email, policy_namespace

router = APIRouter(prefix='/onboarding/actions')
LIFETIME = timedelta(hours=24)
Button = Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{44}$')]


class Link(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    token: str = Field(pattern=r'^[a-f0-9]{32}[A-Za-z0-9_-]{44}$')


class SlackPostBase(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    revision: str = Field(min_length=1, max_length=128)
    channel_id: str = Field(pattern=r'^D[A-Z0-9]{1,63}$')
    message_id: str = Field(pattern=r'^[0-9]{10}\.[0-9]{6}$')


class SlackPost(SlackPostBase):
    callback_data: list[Button] = Field(min_length=1, max_length=1225)


class SlackClick(SlackPostBase):
    callback_data: Button
    sender: str = Field(pattern=r'^[UW][A-Z0-9]{1,63}$')
    callback_id: str = Field(min_length=1, max_length=1024)


def invalid():
    raise HTTPException(403, 'Onboarding action unavailable')


def issue(job, platform, payload, session):
    from .resources import origin

    if not payload['skills']:
        return
    job_id = job['_id']
    if platform == 'slack':
        # Claim has already verified both credentials and the exact configuration.
        prefix = urlsafe_b64encode(bytes.fromhex(job_id)).decode().rstrip('=')
        tokens = [prefix + secrets.token_urlsafe(16) for _ in payload['skills']]
        payload['callback_data'] = tokens
    else:
        tokens = [job_id + secrets.token_urlsafe(33) for _ in payload['skills']]
        payload['skill_urls'] = [origin() + '/#onboarding_action=' + token for token in tokens]
    actions = [dict(skill, token=token) for skill, token in zip(payload['skills'], tokens)]
    db.onboarding_actions.insert_one(dict(_id=job_id, org=cfg.org_id, uid=job['uid'], platform=platform,
        config_id=job['service'], configuration=job['configuration'], expires=now() + LIFETIME,
        version=0, actions=encrypt(actions)), session=session)


def destination(job, peer, channel, session, message_id=None):
    db.onboarding_actions.update_one({'_id': job['_id'], 'org': cfg.org_id, 'uid': job['uid'],
        'config_id': job['service'], 'configuration': job['configuration'], 'peer': {'$exists': False},
        'expires': {'$gt': now()}}, {'$set': {'peer': encrypt(peer), 'channel': encrypt([channel, message_id])}},
        session=session)


def receipt(job, platform, reply, session):
    from . import teams
    from .channels import PATTERNS

    if (set(reply) != {'status', 'recipient', 'channel_id', 'message_id'}
            or not all(isinstance(v, str) and 0 < len(v) <= 512 for v in reply.values())):
        raise ValueError
    peer, channel, post = reply['recipient'], reply['channel_id'], reply['message_id']
    if (not re.fullmatch(PATTERNS[platform], peer)
            or platform == 'teams' and not (re.fullmatch(teams.CHAT, channel) and re.fullmatch(teams.MESSAGE, post))
            or platform == 'jabber' and (channel != peer or not re.fullmatch('[0-9a-f]{32}', post))):
        raise ValueError
    destination(job, peer, channel, session, post)


def load(selector, session):
    from .channels import trusted

    record = db.onboarding_actions.find_one(dict(selector, org=cfg.org_id, expires={'$gt': now()}), session=session)
    if not record:
        invalid()
    platform, key, uid = record['platform'], record['config_id'], record['uid']
    service = db.channel_services.find_one({'org': cfg.org_id, 'platform': platform, '_id': key}, session=session)
    if (not service or hashlib.sha256(service['settings']).hexdigest() != record['configuration']
            or not trusted(platform, decrypt(service['settings']))
            or not db.enrollments.find_one({'org': cfg.org_id, '_id': uid}, {'_id': 1}, session=session)
            or not directory_email(uid, session)):
        invalid()
    path = 'invitation_delivery.' + key
    if not db.users.find_one({'_id': uid, 'org_id': cfg.org_id, path + '.job_id': record['_id'],
                              path + '.status': {'$in': ['initiated', 'success']}}, {'_id': 1}, session=session):
        invalid()
    return record, decrypt(record['actions'])


def save(record, actions, session):
    changed = db.onboarding_actions.update_one({'_id': record['_id'], 'org': cfg.org_id,
        'version': record['version'], 'expires': {'$gt': now()}},
        {'$set': {'actions': encrypt(actions)}, '$inc': {'version': 1}}, session=session)
    if not changed.matched_count:
        invalid()
    record['version'] += 1


def route(record, session, revision=None):
    from .channels import mapped, outbound_routes, lookup

    if 'peer' not in record or 'channel' not in record:
        invalid()
    platform, key, uid = record['platform'], record['config_id'], record['uid']
    peer = decrypt(record['peer'])
    channel, post = decrypt(record['channel'])
    row, policy, routes = outbound_routes(platform, key, session, revision)
    if (policy['platform'] != platform or policy['config_id'] != key or peer == policy['account']
            or not mapped(row, {uid: directory_email(uid, session)}).get(peer)
            or not bound(uid, policy_namespace(policy), peer, session)):
        invalid()
    lookup(platform, policy, channel, peer, routes.get(peer), session)
    return row, policy, routes, peer, channel, post


def check_offer(record, action, session):
    from .resources import links, onboarding_skills

    if not any(skill['name'] == action['name'] and links(skill['message']) == action['message']
               for skill in onboarding_skills(record['uid'], session, assign=False)):
        invalid()


def dispatch(record, action, context, message_id, session):
    from .channels import Inbound, accept_inbound

    row, policy, routes, peer, channel, _ = context
    if record['platform'] == 'slack':
        message_id = channel + ':' + message_id
    data = Inbound(revision=row['revision'], instance=policy['instance'], sender=peer,
                   members=[policy['account'], peer], channel_id=channel, message_id=message_id,
                   thread='onboarding' if record['platform'] == 'jabber' else None,
                   occurred_at=now().isoformat(), text=action['name'])
    accept = accept_inbound(data, record['platform'], record['config_id'], callback=digest(action['token']))
    if accept(session, row, policy, routes) != {'status': 'accepted'}:
        invalid()


def selection(name):
    return 'Onboard skill ' + name


def queue_email(record, action, session):
    uid = record['uid']
    account, email = active_account(uid, session)
    if not account or not email:
        invalid()
    cid = account['url'].rsplit('/', 1)[-1]
    if not cfg.librechat_url or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', cid):
        invalid()
    sequence = db.dm_sequences.find_one_and_update({'_id': cid}, {'$inc': {'seq': 1}},
        upsert=True, return_document=ReturnDocument.AFTER, session=session)
    instant = now()
    # Use the invitation and configuration revision as the receipt scope.
    from .skills.email_delivery.scripts.outbox import message_id
    parent = message_id(record['_id'])
    thread = dict(subject=f'Re: Welcome to {cfg.site_name}', in_reply_to=parent, references=[parent])
    text = selection(action['name'])
    receipt = ChannelInbox(_id=digest('email-action', cfg.org_id, action['token']), org=cfg.org_id,
        platform='email', config_id=record['config_id'], private_uid=uid,
        channel=record['_id'], epoch=record['configuration'], cid=cid, sequence=sequence['seq'],
        created=instant, due=instant, pending=True, interactive=True,
        payload=encrypt(dict(owner=account['owner'], text=text, thread=thread)))
    db.channel_inbox.insert_one(receipt, session=session)
    activity(uid, session, instant)
    return 'Reply queued. [Open Getting started in LibreChat](' + cfg.librechat_url + '/c/' + cid + ')'


def email_target(item, payload, session=None):
    from .channels import trusted

    uid = item['private_uid']
    account, email = active_account(uid, session)
    service = db.channel_services.find_one({'org': cfg.org_id, '_id': item['config_id'], 'platform': 'email'}, session=session)
    if (not account or not email or account['owner'] != payload['owner']
            or account['url'].rsplit('/', 1)[-1] != item['cid']
            or not service or hashlib.sha256(service['settings']).hexdigest() != item['epoch']
            or not trusted('email', decrypt(service['settings']))):
        return None
    return dict(uid=uid, owner=account['owner'], url=account['url'], email=email)


def link(token, uid, confirm):
    def process(session):
        record, actions = load({'_id': token[:32], 'uid': uid,
                                'platform': {'$in': ['teams', 'jabber', 'email']}}, session)
        action = next((a for a in actions if secrets.compare_digest(a['token'], token)), None)
        if not action or 'used' in action:
            invalid()
        check_offer(record, action, session)
        message = action['message']
        if confirm:
            action['used'] = True
            save(record, actions, session)
            if record['platform'] == 'email':
                message = queue_email(record, action, session)
            else:
                context = route(record, session)
                dispatch(record, action, context, context[-1], session)
        return dict(platform=record['platform'], name=action['name'], message=message)

    with mongo.start_session() as session:
        return session.with_transaction(process)


@router.post('/preview')
def preview(data: Link, user=Depends(current)):
    return link(data.token, user['id'], False)


@router.post('/confirm')
def confirm(data: Link, user=Depends(current)):
    return link(data.token, user['id'], True)


def slack(config_id, data, operation):
    tokens = data.callback_data if operation == 'bind' else [data.callback_data]
    job_id = urlsafe_b64decode(tokens[0][:22] + '==').hex()

    def process(session):
        record, actions = load({'_id': job_id, 'platform': 'slack', 'config_id': config_id}, session)
        context = route(record, session, data.revision)
        if context[4] != data.channel_id:
            invalid()
        post = data.message_id
        if operation == 'bind':
            requested = set(tokens)
            batch = [a for a in actions if a['token'] in requested]
            if ([a['token'] for a in batch] != tokens or any(a.get('post', post) != post for a in batch)
                    or any(a.get('post') == post and a['token'] not in requested for a in actions)):
                invalid()
            if any('post' not in a for a in batch):
                for action in batch:
                    action['post'] = post
                save(record, actions, session)
            return None
        selected = next((a for a in actions if secrets.compare_digest(a['token'], data.callback_data)), None)
        if not selected or selected.get('post') != post or context[3] != data.sender:
            invalid()
        accepted = False
        if operation == 'click' and 'used' not in selected:
            callback = digest(data.callback_id)
            if any(a.get('used') == callback for a in actions):
                invalid()
            check_offer(record, selected, session)
            selected['used'] = callback
            save(record, actions, session)
            dispatch(record, selected, context, post, session)
            accepted = True
        return dict(accepted=accepted, version=record['version'],
                    buttons=[dict(text=a['name'], callback_data=a['token']) for a in actions
                             if a.get('post') == post and 'used' not in a])

    with mongo.start_session() as session:
        return session.with_transaction(process)
