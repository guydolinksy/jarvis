"""Private Alfred uploads for Jabber."""
import secrets

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from jarvis_common.mongo import Alfred, Record

from .auth import current
from .core import cfg, count, db, decrypt, digest, encrypt, mongo, now
from .mining import authorize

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
