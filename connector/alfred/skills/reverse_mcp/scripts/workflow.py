"""Outbound Alfred WebSockets and the owner-scoped Jarvis MCP bridge."""
import asyncio
from datetime import timedelta
from time import monotonic, sleep
from uuid import uuid4

from fastapi import HTTPException, WebSocketDisconnect
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from jarvis.core import cfg, db, decrypt, encrypt, now

from ....protocol.socket import DesktopSocket, PREFIX, call_frame, valid_payload
from ...pairing.scripts.workflow import active_scope, live_credential

CALL_SECONDS = 25
LEASE = timedelta(seconds=30)


def _owned(uid):
    if not isinstance(uid, str) or not uid or not db.users.find_one(
            {'_id': uid, 'org_id': cfg.org_id, 'profile': {'$exists': True}}, {'_id': 1}):
        raise HTTPException(403, 'Alfred owner unavailable')


def relay_routes(uid):
    _owned(uid)
    rows = db.alfred_devices.find(
        {'org': cfg.org_id, 'uid': uid, 'created_at': {'$exists': True},
         'expires': {'$exists': False}, **live_credential(), 'relay.until': {'$gt': now()}},
        {'name': 1, 'relay.prefixes': 1})
    return [{'device_id': row['_id'], 'name': row['name'], 'prefixes': row['relay']['prefixes']}
            for row in rows if row['relay']['prefixes']]


def relay_call(uid, device_id, prefix, payload):
    """Queue once on an explicit device. A reconnect cannot inherit an older call."""
    _owned(uid)
    if (not isinstance(device_id, str) or not device_id or not isinstance(prefix, str)
            or not PREFIX.fullmatch(prefix) or not valid_payload(payload)):
        raise HTTPException(422, 'Invalid Alfred tool request')
    key = uuid4().hex
    try:
        frame = call_frame(key, prefix, payload)
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(422, 'Invalid or oversized Alfred tool request') from None
    start = now()
    deadline = monotonic() + CALL_SECONDS
    scope = {**active_scope(uid, device_id), 'relay.prefixes': prefix}
    slot = {'id': key, 'prefix': prefix, 'until': start + timedelta(seconds=CALL_SECONDS),
            'request': encrypt(frame)}
    row = db.alfred_devices.find_one_and_update(
        {**scope, '$and': [live_credential()], 'relay.until': {'$gt': start},
         '$or': [{'relay.slot': {'$exists': False}}, {'relay.slot.until': {'$lte': start}}]},
        {'$set': {'relay.slot': slot}}, projection={'relay.session': 1},
        return_document=ReturnDocument.AFTER)
    if not row:
        raise HTTPException(503, 'Alfred route unavailable or busy')
    bound = {**scope, 'relay.session': row['relay']['session'], 'relay.slot.id': key}
    try:
        while monotonic() < deadline:
            current = now()
            state = db.alfred_devices.find_one(
                {**bound, **live_credential(), 'relay.until': {'$gt': current}, 'relay.slot.until': {'$gt': current}},
                {'relay.slot.answer': 1, 'relay.session': 1})
            if not state:
                raise HTTPException(503, 'Alfred disconnected or access expired. Do not retry automatically.')
            answer = state['relay'].get('slot', {}).get('answer')
            if answer:
                _owned(uid)
                reply = decrypt(answer)
                if 'error' in reply:
                    raise HTTPException(502, 'Local MCP request failed')
                return reply['result']
            sleep(0.15)
        raise HTTPException(504, 'Alfred response timed out. Do not retry automatically.')
    finally:
        db.alfred_devices.update_one(bound, {'$unset': {'relay.slot': ''}})


def _register(scope, session, prefixes):
    _owned(scope['uid'])
    updated = db.alfred_devices.update_one({**scope, **live_credential()}, {'$set': {'relay': {
        'session': session, 'prefixes': prefixes, 'until': now() + LEASE}}})
    if not updated.matched_count:
        raise HTTPException(403)


def _check(bound):
    _owned(bound['uid'])
    row = db.alfred_devices.find_one(
        {**bound, **live_credential(), 'relay.until': {'$gt': now()}}, {'relay.slot.id': 1})
    if not row:
        raise HTTPException(403)
    return 'slot' in row.get('relay', {})


def _claim(bound):
    if not _check(bound):
        return
    instant = now()
    row = db.alfred_devices.find_one_and_update(
        {**bound, **live_credential(), 'relay.until': {'$gt': instant}, 'relay.slot.until': {'$gt': instant},
         'relay.slot.request': {'$exists': True},
         '$expr': {'$in': ['$relay.slot.prefix', {'$ifNull': ['$relay.prefixes', []]}]}},
        {'$unset': {'relay.slot.request': ''}}, projection={'relay.slot.request': 1})
    if row:
        _check(bound)
        return decrypt(row['relay']['slot']['request'])


def _reply(bound, key, rpc):
    _check(bound)
    instant = now()
    # Late and duplicate responses cannot replace another call's result.
    db.alfred_devices.update_one(
        {**bound, **live_credential(), 'relay.until': {'$gt': instant}, 'relay.slot.until': {'$gt': instant},
         'relay.slot.id': key, 'relay.slot.request': {'$exists': False},
         'relay.slot.answer': {'$exists': False}},
        {'$set': {'relay.slot.answer': encrypt(rpc)}})


def _renew(bound):
    _owned(bound['uid'])
    instant = now()
    updated = db.alfred_devices.update_one(
        {**bound, **live_credential(), 'relay.until': {'$gt': instant}},
        {'$set': {'relay.until': instant + LEASE}})
    if not updated.matched_count:
        raise HTTPException(403)


async def serve(desktop: DesktopSocket, device, token_hash):
    scope = {**active_scope(device['uid'], device['_id']), 'token_hash': token_hash}
    session = uuid4().hex
    bound = {**scope, 'relay.session': session}
    try:
        prefixes = await desktop.open()
        await asyncio.to_thread(_register, scope, session, prefixes)
        await desktop.ready(initial=True)
        poll = monotonic()
        while True:
            await desktop.keepalive()
            if monotonic() >= poll:
                outgoing = await asyncio.to_thread(_claim, bound)
                if outgoing:
                    await desktop.send(outgoing)
                poll = monotonic() + 0.4
            try:
                event, value = await desktop.receive(max(0.01, poll - monotonic()))
            except TimeoutError:
                continue
            if event == 'pong':
                await asyncio.to_thread(_renew, bound)
                desktop.acknowledge_pong()
            elif event == 'register':
                await asyncio.to_thread(_register, bound, session, value)
                await desktop.ready()
            elif event == 'response':
                await asyncio.to_thread(_reply, bound, *value)
    except WebSocketDisconnect:
        pass
    except (ValueError, RecursionError, HTTPException):
        await desktop.close(1008)
    except (TimeoutError, PyMongoError):
        await desktop.close(1011)
    finally:
        await asyncio.to_thread(db.alfred_devices.update_one, bound, {'$unset': {'relay': ''}})
