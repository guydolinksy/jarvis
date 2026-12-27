"""Private Alfred uploads for Jabber and Outlook."""
import secrets
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .auth import current
from .core import db, digest
from .skills.alfred_records.scripts.records import ingest, key
from .mining import authorize

router = APIRouter()
Platform = Literal['jabber', 'outlook']
TOKEN = '/alfred/{platform}/token'


@router.get(TOKEN)
def status(platform: Platform, user=Depends(current)):
    return {'configured': bool(db.alfred.find_one(key(user['id'], platform), {'_id': 1}))}


@router.post(TOKEN)
def issue(platform: Platform, user=Depends(current)):
    authorize(user['id'], platform)
    token = secrets.token_urlsafe(48)
    owner = key(user['id'], platform)
    extra = {'uid': user['id'], 'platform': platform} if platform == 'outlook' else {}
    db.alfred.update_one(owner, {'$set': dict(extra, token_hash=digest(token)),
                                 '$setOnInsert': {'grant_epoch': secrets.token_hex(16)}}, upsert=True)
    return {'token': token}


@router.delete(TOKEN, status_code=204)
def revoke(platform: Platform, user=Depends(current)):
    db.alfred.delete_one(key(user['id'], platform))


class Upload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_id: str = Field(min_length=1, max_length=1024)
    content: str = Field(min_length=1, max_length=500000)
    provenance: dict


@router.post('/alfred/{platform}/records')
def upload(platform: Platform, data: Upload, bearer: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
    return ingest(platform, data, digest(bearer.credentials))
