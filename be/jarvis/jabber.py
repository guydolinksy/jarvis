"""Private Alfred uploads and the organization-owned Jabber sender."""
import secrets
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from jarvis_common.mongo import Alfred, Record

from .auth import current, is_admin, issuer_settings
from .core import cfg, count, db, decrypt, digest, encrypt, mongo, now
from .mining import authorize
from .channels import enabled_sender, premap_onboarding

router = APIRouter()
TOKEN = '/alfred/jabber/token'


@router.get(TOKEN)
def status(user=Depends(current)):
    return {'configured': bool(db.alfred.find_one({'_id': user['id']}, {'_id': 1}))}


@router.post(TOKEN)
def issue(user=Depends(current)):
    authorize(user['id'], 'jabber')
    token = secrets.token_urlsafe(48)
    db.alfred.replace_one({'_id': user['id']}, Alfred(_id=user['id'], org=cfg.org_id, token_hash=digest(token)),
                          upsert=True)
    return {'token': token}


@router.delete(TOKEN, status_code=204)
def revoke(user=Depends(current)):
    db.alfred.delete_one({'_id': user['id']})


class Upload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_id: str = Field(min_length=1, max_length=1024)
    content: str = Field(min_length=1, max_length=500000)
    provenance: dict


@router.post('/alfred/jabber/records')
def upload(data: Upload, bearer: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
    token_hash = digest(bearer.credentials)

    def persist(session):
        owner = db.alfred.find_one({'org': cfg.org_id, 'token_hash': token_hash}, session=session)
        if not owner:
            raise HTTPException(403, 'Invalid upload token')
        uid = owner['_id']
        authorize(uid, 'jabber', session)
        source = 'mining:jabber:' + uid
        key = digest(cfg.org_id, source, data.record_id)
        body = dict(data.model_dump(), operation='upsert', source_id=source, source_version=1,
                    access={'resolved': True, 'users': [uid]})
        previous = db.records.find_one({'_id': key}, session=session)
        if previous:
            if digest(decrypt(previous['body'])) != digest(body):
                raise HTTPException(409, 'Conflicting record')
            count('duplicates', session)
            return {'status': 'duplicate'}
        db.records.insert_one(Record(_id=key, org=cfg.org_id, version=1, users=[uid],
                                   body=encrypt(body), pending=True, due=now()), session=session)
        count('accepted', session)
        return {'status': 'accepted'}

    with mongo.start_session() as session:
        try:
            return session.with_transaction(persist)
        except DuplicateKeyError:
            return session.with_transaction(persist)


def can_send(uid):
    if not (cfg.jabber_mcp_url and cfg.jabber_mcp_token and cfg.jabber_config_token):
        return False
    sso = issuer_settings()
    if not db.users.find_one({'_id': uid, 'org_id': cfg.org_id}, {'_id': 1}):
        return False
    query = {'user': uid, 'org': cfg.org_id, 'revision': sso['session_revision'],
             'administrator': True, 'expires': {'$gt': now()}}
    return bool(db.sessions.find_one(query, {'_id': 1}) and is_admin(uid, sso))


def send(uid, args):
    if not can_send(uid):
        raise HTTPException(403, 'Active administrator sign-in required')
    return submit(args)


def submit(args):
    if not (cfg.jabber_mcp_url and cfg.jabber_mcp_token and cfg.jabber_config_token):
        raise HTTPException(503, 'Jabber sender unavailable')
    if (not isinstance(args, dict) or set(args) not in ({'recipient', 'text'}, {'recipient', 'text', 'thread'})
            or not isinstance(args.get('thread', ''), str)
            or not 1 <= len(args.get('thread', 'onboarding').strip()) <= 1024
            or not isinstance(args['text'], str) or not args['text'].strip()
            or len(args['text']) > 4000 or args['recipient'].lower() not in {j.lower() for j in enabled_sender()['allowed_recipients']}):
        raise HTTPException(422, 'Invalid or unauthorized message')
    if args.get('thread') == 'onboarding':
        premap_onboarding(args['recipient'].lower())
    return call_sender('send_jabber_message', args)


def call_sender(tool, args):
    request_id = uuid4().hex
    try:
        response = httpx.post(cfg.jabber_mcp_url, timeout=30, trust_env=False, follow_redirects=False, headers={
            'Authorization': 'Bearer ' + cfg.jabber_mcp_token.get_secret_value(),
            'Accept': 'application/json, text/event-stream',
            'MCP-Protocol-Version': '2025-06-18'},
            json={'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/call',
                  'params': {'name': tool, 'arguments': args}})
        reply = response.raise_for_status().json()
        if reply['id'] != request_id or reply['result'].get('isError') or not reply['result']['content']:
            raise ValueError
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(502, 'Send unconfirmed. Do not retry automatically.') from None
    return {'status': 'submitted', 'delivery': 'unconfirmed'}
