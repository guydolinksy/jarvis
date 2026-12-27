"""Invited-channel discovery, user choices and per-owner delivery receipts."""
import re
from datetime import datetime, timedelta
from typing import Literal
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from pymongo import UpdateOne

from jarvis_common.mongo import ChannelInbox, GroupEvent

from . import teams
from .auth import current
from .core import cfg, db, decrypt, digest, encrypt, mongo, now

router = APIRouter()
FRESH = timedelta(minutes=5)


class Policy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    policy: Literal['opt_in', 'opt_out']


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    ids: list[str] = Field(min_length=1, max_length=10000)
    active: bool


def service_scope(policy):
    return digest(cfg.org_id, policy['config_id'], policy['platform'], policy['instance'], policy['account'])


def trusted_room(policy, channel):
    if policy['platform'] != 'jabber':
        return True
    local, sep, domain = channel.partition('@')
    return bool(local and sep and domain.lower() in policy.get('muc_domains', []))


def revoke_untrusted(policy, session):
    for room in db.invited_rooms.find({'scope': service_scope(policy), 'joined': True},
                                      {'info': 1}, session=session):
        if not trusted_room(policy, decrypt(room['info'])['channel_id']):
            db.invited_rooms.update_one({'_id': room['_id']}, {'$set': {'joined': False}},
                                        session=session)


def known(policy, session):
    return [decrypt(room['info'])['channel_id'] for room in db.invited_rooms.find(
        {'scope': service_scope(policy), 'joined': True}, {'info': 1}, session=session)
        if trusted_room(policy, decrypt(room['info'])['channel_id'])]


def visible(uid, session=None, ids=None):
    query = {'org': cfg.org_id, 'uid': uid, 'present': True}
    if ids is not None:
        query['_id'] = {'$in': ids}
    choices = list(db.chat_choices.find(query, session=session))
    rooms = {r['_id']: r for r in db.invited_rooms.find({
        '_id': {'$in': [c['room'] for c in choices]}, 'joined': True,
        'expires': {'$gt': now()}}, session=session)}
    if not rooms:
        return
    from .channels import eligible
    services = {}
    for row in db.channel_routes.find({'org': cfg.org_id}, session=session):
        policy = decrypt(row['policy'])
        if policy.get('config_id') == row['_id']:
            services[service_scope(policy)] = (
                row['since'], decrypt(row['routes']), eligible(policy, session), policy)
    for choice in choices:
        room = rooms.get(choice['room'])
        if not room or room['scope'] not in services:
            continue
        activation, routes, current_routes, policy = services[room['scope']]
        if not trusted_room(policy, decrypt(room['info'])['channel_id']):
            continue
        peer = decrypt(choice['peer'])
        route = routes.get(peer)
        verified = current_routes.get(peer)
        if (activation == room['activation'] and route and verified and route['uid'] == uid
                and all(verified[k] == route[k] for k in ('uid', 'owner', 'cid'))
                and route['epoch'] == choice['epoch']):
            yield choice, room


@router.get('/settings/chats')
def chats(user=Depends(current)):
    uid = user['id']
    policy = db.chat_policies.find_one({'_id': uid}) or {}
    rows = [dict(decrypt(room['info']), id=choice['_id'], active=choice['active'])
            for choice, room in visible(uid)]
    return {'policy': policy.get('policy', 'opt_out'), 'chats': rows}


@router.put('/settings/chats/policy', status_code=204)
def update_policy(data: Policy, user=Depends(current)):
    db.chat_policies.update_one({'_id': user['id']}, {'$set': {
        'org': cfg.org_id, 'policy': data.policy}}, upsert=True)


@router.put('/settings/chats', status_code=204)
def update_selection(data: Selection, user=Depends(current)):
    uid = user['id']
    if len(set(data.ids)) != len(data.ids) or any(not re.fullmatch('[a-f0-9]{64}', i) for i in data.ids):
        raise HTTPException(422, 'Invalid selection')

    def change(session):
        if sum(1 for _ in visible(uid, session, data.ids)) != len(data.ids):
            raise HTTPException(409, 'Refresh chat selection')
        db.chat_choices.update_many({'_id': {'$in': data.ids}, 'uid': uid,
            'active': {'$ne': data.active}}, {'$set': {'active': data.active,
            'changed': now(), 'version': uuid4().hex}}, session=session)

    with mongo.start_session() as session:
        session.with_transaction(change)


def members(data, policy):
    if data.instance != policy['instance'] or data.members is None:
        raise HTTPException(422, 'Instance and complete membership required')
    patterns = {'teams': teams.CHAT, 'slack': r'[CG][A-Z0-9]{1,63}', 'mattermost': r'[a-z0-9]{26}',
                'jabber': r'[^@/\s]+@[^@/\s]+'}
    if not re.fullmatch(patterns[policy['platform']], data.channel_id):
        raise HTTPException(422, 'Invalid group channel')
    ids = set(data.members)
    if policy['platform'] == 'teams' and any(not re.fullmatch(teams.MEMBER, member)
                                              for member in ids - {policy['account']}):
        raise HTTPException(422, 'Invalid Teams group membership')
    if len(ids) != len(data.members) or any(not v or len(v) > 512 or not v.isprintable() or v.strip() != v for v in ids):
        raise HTTPException(422, 'Invalid membership')
    if ids and policy['account'] not in ids:
        raise HTTPException(403, 'The service account is not a member')
    return ids


def discover(data, row, policy, routes, key, session):
    ids = members(data, policy)
    instant = now()
    previous = db.invited_rooms.find_one({'_id': key}, session=session)
    continuous = (previous and previous['joined'] and previous['activation'] == row['since']
                  and previous['expires'] > instant and bool(ids))
    since = previous['since'] if continuous else instant.isoformat()
    info = dict(platform=policy['platform'], instance=policy['instance'],
                config_id=policy['config_id'], account=policy['account'],
                channel_id=data.channel_id, name=data.name or data.channel_id)
    snapshot = dict(config_id=policy['config_id'], scope=service_scope(policy), activation=row['since'], since=since,
                    info=encrypt(info), members=digest(sorted(ids)), joined=bool(ids),
                    expires=instant + FRESH)
    if not continuous:
        snapshot.update(cursor=None, cursor_hash=digest(None))
    db.invited_rooms.update_one({'_id': key}, {'$set': snapshot}, upsert=True, session=session)

    # A user's preference is sampled only on first discovery. Leaving and
    # rejoining changes eligibility, never the saved active flag.
    targets = {}
    for peer in ids.intersection(routes):
        route = routes[peer]
        uid = route['uid']
        # Multiple platform identities for one principal are ambiguous.
        targets[uid] = None if uid in targets else (peer, route)
    targets = {uid: value for uid, value in targets.items() if value is not None}
    defaults = {p['_id']: p['policy'] for p in db.chat_policies.find(
        {'_id': {'$in': list(targets)}}, session=session)}
    old = {c['uid']: c for c in db.chat_choices.find({'room': key}, session=session)}
    changes = []
    for uid, (peer, route) in targets.items():
        existing = old.get(uid)
        if continuous and existing and existing['present'] and existing['epoch'] == route['epoch']:
            continue
        identifier = digest(key, uid)
        changes.append(UpdateOne({'_id': identifier}, {
            '$setOnInsert': {'uid': uid, 'org': cfg.org_id, 'room': key, 'changed': instant,
                             'active': not data.require_opt_in and defaults.get(uid, 'opt_out') == 'opt_out'},
            '$set': {'present': True, 'joined': instant, 'version': uuid4().hex,
                     'epoch': route['epoch'], 'peer': encrypt(peer)}}, upsert=True))
    if changes:
        db.chat_choices.bulk_write(changes, session=session)
    db.chat_choices.update_many({'room': key, 'present': True, 'uid': {'$nin': list(targets)}},
                                {'$set': {'present': False}}, session=session)
    return dict(since=since, cursor=decrypt(previous['cursor']) if continuous and previous.get('cursor') else None)


def accept(data, row, policy, routes, key, session):
    ids = members(data, policy)
    if not ids or data.sender not in ids or data.sender == policy['account']:
        raise HTTPException(403, 'Invalid group sender')
    try:
        stamp = datetime.fromisoformat(data.occurred_at)
        if stamp.utcoffset() != timedelta(0) or stamp > now() + timedelta(minutes=1):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(422, 'Expected UTC message timestamp') from None
    room = db.invited_rooms.find_one({'_id': key, 'joined': True, 'activation': row['since'],
                                      'expires': {'$gt': now()}}, session=session)
    if not room or room['members'] != digest(sorted(ids)):
        raise HTTPException(409, 'Refresh channel membership')
    event = digest('group', key, data.message_id)
    if db.group_events.find_one({'_id': event}, {'_id': 1}, session=session):
        return {'status': 'duplicate'}

    # Freeze the recipient set in the same transaction as the event receipt.
    # Retries after a policy change can never expand that set.
    sequence = room.get('sequence', 0) + 1
    db.invited_rooms.update_one({'_id': key}, {'$set': {'sequence': sequence}}, session=session)
    deliveries = []
    for choice in db.chat_choices.find({'room': key, 'present': True, 'active': True}, session=session):
        peer = decrypt(choice['peer'])
        route = routes.get(peer)
        if (peer not in ids or not route or route['uid'] != choice['uid']
                or route['epoch'] != choice['epoch'] or stamp < max(choice['joined'], choice['changed'],
                    datetime.fromisoformat(route['since']), datetime.fromisoformat(room['since']))):
            continue
        cid = choice.get('created_cid') or str(uuid5(NAMESPACE_URL, 'jarvis:group-channel:' + digest(
            choice['_id'], route['owner'], route['uid'])))
        deliveries.append(ChannelInbox(_id=digest(event, choice['uid']), org=cfg.org_id, platform=policy['platform'],
            config_id=policy['config_id'],
            channel=key, choice=choice['_id'], version=choice['version'], event=event, epoch=route['epoch'],
            cid=cid, sequence=sequence, created=now(), due=now(), pending=True,
            interactive=peer == data.sender))
    receipt = GroupEvent(_id=event, config_id=policy['config_id'], remaining=len(deliveries))
    if deliveries:
        receipt['payload'] = encrypt(dict(channel_id=data.channel_id, text=data.text, sender=data.sender, thread=data.thread,
                                          message_id=data.message_id))
        db.channel_inbox.insert_many(deliveries, session=session)
    db.group_events.insert_one(receipt, session=session)
    return {'status': 'accepted'}


def target(item, row, eligible, session=None):
    choice = db.chat_choices.find_one({'_id': item['choice'], 'room': item['channel'],
        'version': item['version'], 'present': True, 'active': True, 'epoch': item['epoch']}, session=session)
    if not choice or not row:
        return None
    room = db.invited_rooms.find_one({'_id': item['channel'], 'joined': True,
        'expires': {'$gt': now()}, 'activation': row['since']}, session=session)
    if not room or not trusted_room(decrypt(row['policy']), decrypt(room['info'])['channel_id']):
        return None
    peer = decrypt(choice['peer'])
    route = decrypt(row['routes']).get(peer)
    if not route or route['uid'] != choice['uid'] or route['epoch'] != item['epoch']:
        return None
    current = eligible(decrypt(row['policy']), session, row).get(peer)
    if not current or any(current[k] != route[k] for k in ('uid', 'owner', 'cid')):
        return None
    # Retain the verified recipient's platform identity for this private turn.
    return dict(route, recipient_peer=peer)


def finish(item, selector, outcome):
    def commit(session):
        result = db.channel_inbox.update_one({**selector, 'pending': True}, {
            '$set': dict(outcome, pending=False), '$unset': {'lease': '', 'held': ''}}, session=session)
        if result.matched_count:
            key = {'_id': item['event']}
            db.group_events.update_one(key, {'$inc': {'remaining': -1}}, session=session)
            db.group_events.update_one({**key, 'remaining': 0}, {'$unset': {'payload': ''}}, session=session)
    with mongo.start_session() as session:
        session.with_transaction(commit)
