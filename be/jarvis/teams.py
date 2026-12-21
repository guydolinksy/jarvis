"""Organizational Teams chat identifiers and service-scoped checkpoints."""
import re

from fastapi import HTTPException

from jarvis_common.codec import normalize_email

from .core import db, decrypt, now

MEMBER = r'8:orgid:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
CHAT = r'19:[A-Za-z0-9_.:+%=-]+@(?:thread\.v2|unq\.gbl\.spaces)'
MESSAGE = r'[0-9]{1,32}'


def address(value):
    email = normalize_email(value)
    if len(email) > 254 or not re.fullmatch(r'[^@\s/\\\x00-\x1f\x7f]+@[^@\s/\\\x00-\x1f\x7f]+', email):
        raise HTTPException(422, 'Invalid Teams account address')
    return email


def cursors(scope, activation, session):
    query = {'scope': scope, 'activation': activation, 'cursor': {'$ne': None}}
    result = {}
    for entry in db.dm_offsets.find(query, session=session):
        result[decrypt(entry['channel'])] = decrypt(entry['cursor'])
    for room in db.invited_rooms.find({**query, 'joined': True, 'expires': {'$gt': now()}}, session=session):
        result[decrypt(room['info'])['channel_id']] = decrypt(room['cursor'])
    return result
