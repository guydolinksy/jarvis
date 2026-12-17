import base64
import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr

from .core import cfg, db, decrypt, digest, encrypt, now, secure

router = APIRouter()
callback_url = cfg.public_url + '/api/v1/auth/callback'


def config():
    row = db.sso.find_one({'_id': cfg.org_id})
    if row:
        return row
    return dict(issuer=cfg.oidc_issuer, client_id=cfg.oidc_client_id,
                secret=encrypt(cfg.oidc_client_secret.get_secret_value()),
                admin_emails=cfg.admin_emails, revision='initial')


def discover(issuer):
    data = httpx.get(secure(issuer) + '/.well-known/openid-configuration').raise_for_status().json()
    if data['issuer'] != issuer:
        raise HTTPException(400, 'Issuer mismatch')
    for key in ('authorization_endpoint', 'token_endpoint', 'jwks_uri'):
        secure(data[key])
    return data


def current(request: Request):
    session = db.sessions.find_one({'_id': digest(request.cookies.get('jarvis', '')),
                                    'expires': {'$gt': now()}, 'org': cfg.org_id})
    settings = config()
    if not session or session['revision'] != settings['revision']:
        raise HTTPException(401, 'Sign in required')
    row = db.users.find_one({'_id': session['user'], 'org_id': cfg.org_id})
    if not row:
        raise HTTPException(401, 'Account unavailable')
    profile = decrypt(row['profile'])
    return dict(id=row['_id'], org_id=cfg.org_id, **profile,
                admin=profile['email'].casefold() in {e.casefold() for e in settings['admin_emails']})


def admin(user=Depends(current)):
    if not user['admin']:
        raise HTTPException(403, 'Administrator required')
    return user


@router.get('/me')
def me(user=Depends(current)):
    return user


@router.get('/auth/login')
def login():
    settings = config()
    oidc = discover(settings['issuer'])
    state, nonce, verifier = [secrets.token_urlsafe(48) for _ in range(3)]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    db.logins.insert_one(dict(_id=digest(state), nonce=nonce, verifier=encrypt(verifier),
                              revision=settings['revision'], expires=now() + timedelta(minutes=5)))
    params = dict(client_id=settings['client_id'], response_type='code', redirect_uri=callback_url,
                  scope='openid profile email', state=state, nonce=nonce,
                  code_challenge=challenge, code_challenge_method='S256')
    result = RedirectResponse(oidc['authorization_endpoint'] + '?' + urlencode(params))
    result.set_cookie('jarvis_login', state, secure=True, httponly=True, samesite='lax', max_age=300)
    return result


@router.get('/auth/callback')
def callback(request: Request, state: str, code: str):
    settings = config()
    if not secrets.compare_digest(state.encode(), request.cookies.get('jarvis_login', '').encode()):
        raise HTTPException(401, 'Invalid sign-in state')
    flow = db.logins.find_one_and_delete({'_id': digest(state), 'expires': {'$gt': now()},
                                          'revision': settings['revision']})
    if not flow:
        raise HTTPException(401, 'Expired sign-in')
    oidc = discover(settings['issuer'])
    token = httpx.post(oidc['token_endpoint'], data={
        'grant_type': 'authorization_code', 'code': code, 'redirect_uri': callback_url,
        'code_verifier': decrypt(flow['verifier'])},
        auth=(settings['client_id'], decrypt(settings['secret']))).raise_for_status().json()['id_token']
    try:
        keys = jwt.PyJWKSet.from_dict(httpx.get(oidc['jwks_uri']).raise_for_status().json())
        key = keys[jwt.get_unverified_header(token)['kid']]
        claims = jwt.decode(token, key.key, algorithms=['RS256', 'ES256'],
                            issuer=settings['issuer'], audience=settings['client_id'],
                            options={'require': ['sub', 'exp', 'iat', 'email', 'nonce']})
    except (jwt.PyJWTError, KeyError):
        raise HTTPException(401, 'Invalid identity')
    if (claims['nonce'] != flow['nonce'] or claims.get('email_verified') is not True
            or claims.get('azp', settings['client_id']) != settings['client_id']):
        raise HTTPException(401, 'Unverified identity')
    uid = digest(cfg.org_id, settings['issuer'], claims['sub'])
    db.users.update_one({'_id': uid}, {'$set': {
        'org_id': cfg.org_id, 'profile': encrypt(dict(email=claims['email'],
                                                      name=claims.get('name') or claims['email']))}},
        upsert=True)
    sid = secrets.token_urlsafe(48)
    db.sessions.insert_one(dict(_id=digest(sid), user=uid, org=cfg.org_id,
                                revision=settings['revision'], expires=now() + timedelta(hours=8)))
    result = RedirectResponse(cfg.public_url + '/', status_code=303)
    result.delete_cookie('jarvis_login')
    result.set_cookie('jarvis', sid, secure=True, httponly=True, samesite='lax', max_age=28800)
    return result


@router.post('/auth/logout', status_code=204)
def logout(request: Request, response: Response):
    db.sessions.delete_one({'_id': digest(request.cookies.get('jarvis', ''))})
    response.delete_cookie('jarvis')


class SSO(BaseModel):
    issuer: str
    client_id: str = Field(min_length=1)
    client_secret: SecretStr | None = Field(default=None, min_length=1)
    admin_emails: list[str] = Field(min_length=1)


def public(row):
    return dict(issuer=row['issuer'], client_id=row['client_id'],
                admin_emails=row['admin_emails'], client_secret_configured=bool(row['secret']))


@router.get('/sso')
def get_sso(user=Depends(admin)):
    return public(config())


@router.put('/sso')
def put_sso(data: SSO, user=Depends(admin)):
    old = config()
    if (data.issuer, data.client_id) != (old['issuer'], old['client_id']) and not data.client_secret:
        raise HTTPException(422, 'Supply a new secret when changing issuer or client')
    if any('@' not in e or e.strip() != e for e in data.admin_emails):
        raise HTTPException(422, 'Invalid administrator email')
    try:
        discover(data.issuer)
    except (ValueError, KeyError, httpx.HTTPError):
        raise HTTPException(422, 'Cannot discover OIDC issuer')
    row = data.model_dump(exclude={'client_secret'})
    row['revision'] = secrets.token_hex(16)
    row['secret'] = encrypt(data.client_secret.get_secret_value()) if data.client_secret else old['secret']
    db.sso.replace_one({'_id': cfg.org_id}, row, upsert=True)
    return public(row)
