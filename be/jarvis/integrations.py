from datetime import timedelta
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr

from .auth import current
from .core import cfg, db, decrypt, encrypt, now, secure

router = APIRouter()


class Key(BaseModel):
    api_key: SecretStr = Field(min_length=1, max_length=4096)


@router.get('/settings')
def settings(user=Depends(current)):
    return {'litellm_key_configured': bool(db.users.find_one(
        {'_id': user['id'], 'litellm': {'$exists': True}}, {'_id': 1}))}


@router.put('/settings/litellm', status_code=204)
def store_key(data: Key, user=Depends(current)):
    db.users.update_one({'_id': user['id']}, {'$set': {'litellm': encrypt(data.api_key.get_secret_value())},
                                           '$unset': {'generating': ''}})


class Chat(BaseModel):
    model: str = Field(min_length=1, max_length=256)
    prompt: str = Field(min_length=1, max_length=100000)


class NoKeyError(Exception):
    pass


def complete(uid, data):
    row = db.users.find_one({'_id': uid}, {'litellm': 1})
    if not row.get('litellm'):
        raise NoKeyError
    r = httpx.post(secure(cfg.litellm_url) + '/chat/completions',
                   headers={'Authorization': 'Bearer ' + decrypt(row['litellm'])},
                   json={'model': data.model, 'messages': [{'role': 'user', 'content': data.prompt}]},
                   timeout=120)
    if r.status_code == 401:
        raise HTTPException(401, 'LiteLLM rejected the supplied key')
    return {'answer': r.raise_for_status().json()['choices'][0]['message']['content']}


@router.post('/litellm/chat')
def chat(data: Chat, user=Depends(current)):
    if not cfg.litellm_url:
        raise HTTPException(503, 'LiteLLM is disabled')
    uid = user['id']
    try:
        return complete(uid, data)
    except NoKeyError:
        if not cfg.litellm_master_key:
            return {'key_required': True, 'message': cfg.missing_key_message,
                    'reply_endpoint': '/api/v1/settings/litellm'}
    lease = uuid4().hex
    claim = db.users.update_one({'_id': uid, 'litellm': {'$exists': False},
                                 '$or': [{'generating': {'$exists': False}},
                                         {'generating.until': {'$lte': now()}}]},
                                {'$set': {'generating': {'id': lease, 'until': now() + timedelta(minutes=2)}}})
    if not claim.modified_count:
        raise HTTPException(409, 'Key provisioning in progress, retry')
    result = httpx.post(secure(cfg.litellm_url) + '/key/generate',
                        headers={'Authorization': 'Bearer ' + cfg.litellm_master_key.get_secret_value()},
                        json={'user_id': uid}, timeout=30).raise_for_status().json()
    db.users.update_one({'_id': uid, 'generating.id': lease},
                        {'$set': {'litellm': encrypt(result['key'])}, '$unset': {'generating': ''}})
    return complete(uid, data)


class Skill(BaseModel):
    name: str = Field(pattern=r'^[a-z0-9-]{1,64}$')
    description: str = Field(min_length=1, max_length=1024)
    body: str = Field(min_length=1, max_length=200000)
    alwaysApply: bool = False


class SkillFile(BaseModel):
    content: str = Field(min_length=1, max_length=200000)
    expectedVersion: int = Field(ge=0)


def management(uid, method, path, body):
    client = cfg.skill_clients.get(uid)
    if not client or not cfg.librechat_url:
        raise HTTPException(403, 'No approved skill identity')
    auth = httpx.post(secure(client.token_url), auth=(client.client_id, client.client_secret.get_secret_value()),
                      data={'grant_type': 'client_credentials', 'scope': client.scope}).raise_for_status().json()
    response = httpx.request(method, secure(cfg.librechat_url) + '/api/agents/v1/skills' + path,
                             headers={'Authorization': 'Bearer ' + auth['access_token']},
                             json=body.model_dump(), timeout=30)
    if response.status_code in (400, 403, 404, 409, 422):
        raise HTTPException(response.status_code, 'Skill operation rejected')
    return response.raise_for_status().json()


@router.post('/skills')
def create_skill(data: Skill, user=Depends(current)):
    return management(user['id'], 'POST', '', data)


@router.put('/skills/{skill_id}/files/SKILL.md')
def write_skill(skill_id: str, data: SkillFile, user=Depends(current)):
    if not skill_id.replace('-', '').replace('_', '').isalnum():
        raise HTTPException(422, 'Invalid skill ID')
    return management(user['id'], 'PUT', '/' + skill_id + '/files/SKILL.md', data)
