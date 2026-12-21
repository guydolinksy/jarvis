import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .auth import current
from .core import cfg, db, decrypt, encrypt, http_url
from .credentials import change_key, credential_status

router = APIRouter()


class Key(BaseModel):
    api_key: SecretStr = Field(min_length=1, max_length=4096)


@router.get('/settings')
def settings(user=Depends(current)):
    key = {'_id': user['id'], 'org': cfg.org_id}
    prompt = db.user_prompts.find_one(key, {'prompt': 1})
    onboarding = db.onboarding.find_one({**key, 'uid': user['id']}, {'prompt': 1})
    default = onboarding.get('prompt') if onboarding else None
    return {'system_prompt': decrypt(prompt['prompt']) if prompt else '',
            'onboarding_system_prompt': decrypt(default) if default else '',
            **credential_status(user['id'])}


class Prompt(BaseModel):
    model_config = ConfigDict(extra='forbid')
    system_prompt: str = Field(max_length=16000)


@router.put('/settings/prompt', status_code=204)
def store_prompt(data: Prompt, user=Depends(current)):
    key = {'_id': user['id'], 'org': cfg.org_id}
    if data.system_prompt.strip():
        db.user_prompts.update_one(key, {'$set': {'prompt': encrypt(data.system_prompt)}}, upsert=True)
    else:
        db.user_prompts.delete_one(key)


@router.put('/settings/litellm', status_code=204)
def store_key(data: Key, user=Depends(current)):
    change_key(user['id'], data.api_key.get_secret_value())


@router.delete('/settings/litellm', status_code=204)
def revoke_key(user=Depends(current)):
    change_key(user['id'], None)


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
    # Skills use their own machine credentials and may use the public origin.
    base = cfg.librechat_internal_url or cfg.librechat_url
    if not client or not base:
        raise HTTPException(403, 'No approved skill identity')
    if not cfg.librechat_internal_url:
        base = http_url(base)
    auth = httpx.post(http_url(client.token_url), auth=(client.client_id, client.client_secret.get_secret_value()),
                      data={'grant_type': 'client_credentials', 'scope': client.scope}).raise_for_status().json()
    response = httpx.request(method, base + '/api/agents/v1/skills' + path,
                             trust_env=False, follow_redirects=False,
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
