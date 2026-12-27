import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from functools import cache
from typing import Literal
from urllib.parse import urlencode

from cryptography.fernet import InvalidToken
import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from jarvis_common.mongo import Login, Membership, Session

from .identity import authenticated_uid, bound, normalize_email, oidc_login
from .core import cfg, db, mongo, decrypt, digest, encrypt, now, http_url

router = APIRouter()
RESOURCE_COOKIE = '__Secure-jarvis-userinfo'
SESSION_PATH = '/api' if cfg.local_chat_origin else '/'
LOGIN_PATH = '/api/v1/auth/callback' if cfg.local_chat_origin else '/'
RESOURCE_PATH = '/api/v1/resources'
callback_url = cfg.public_url + '/api/v1/auth/callback'


@cache
def oidc_tls():
    context = httpx.create_ssl_context(trust_env=False)
    if cfg.oidc_ca_file:
        context.load_verify_locations(cafile=cfg.oidc_ca_file)
    return context


def issuer_settings():
    # Workers share membership evidence without needing the API client credentials.
    revision = digest('ldap-v1', cfg.oidc_issuer, cfg.oidc_admin_group)
    return dict(issuer=cfg.oidc_issuer, client_id=cfg.oidc_client_id, revision=revision,
                session_revision=digest(revision, cfg.oidc_client_id))


def discover(issuer):
    data = httpx.get(http_url(issuer) + '/.well-known/openid-configuration',
                     verify=oidc_tls(), follow_redirects=False, trust_env=False, timeout=8).raise_for_status().json()
    if not isinstance(data, dict) or data.get('issuer') != issuer:
        raise HTTPException(400, 'Issuer mismatch')
    for key in ('authorization_endpoint', 'token_endpoint', 'jwks_uri'):
        endpoint = http_url(data[key])
        if issuer.startswith('https://') and not endpoint.startswith('https://'):
            raise HTTPException(502, 'Insecure OIDC endpoint')
    return data


def is_admin(uid, settings):
    return bool(db.memberships.find_one({'_id': uid, 'org': cfg.org_id, 'issuer': cfg.oidc_issuer,
        'revision': settings['revision'], 'administrator': True,
        'expires': {'$gt': now()}}, {'_id': 1}))


def current(request: Request):
    session = db.sessions.find_one({'_id': digest(request.cookies.get('jarvis', '')),
                                    'expires': {'$gt': now()}, 'org': cfg.org_id})
    settings = issuer_settings()
    if not session or session['revision'] != settings['session_revision']:
        raise HTTPException(401, 'Sign in required')
    row = db.users.find_one({'_id': session['user'], 'org_id': cfg.org_id})
    if not row or not row.get('profile'):
        raise HTTPException(401, 'Account unavailable')
    profile = decrypt(row['profile'])
    if authenticated_uid(profile.get('email')) != row['_id']:
        raise HTTPException(401, 'Account identity changed. Sign in again.')
    return dict(id=row['_id'], org_id=cfg.org_id, **profile,
                admin=session.get('administrator') is True and is_admin(row['_id'], settings))


def admin(user=Depends(current)):
    if not user['admin']:
        raise HTTPException(403, 'Administrator required')
    return user


@router.get('/me')
def me(user=Depends(current)):
    return user


@router.get('/auth/login')
def login(platform: Literal['slack', 'jabber', 'mattermost', 'email', 'outlook'] | None = None):
    settings = issuer_settings()
    oidc = discover(settings['issuer'])
    state, nonce, verifier = [secrets.token_urlsafe(48) for _ in range(3)]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    db.logins.insert_one(Login(_id=digest(state), nonce=nonce, platform=platform, verifier=encrypt(verifier),
                              revision=settings['session_revision'], expires=now() + timedelta(minutes=5)))
    params = dict(client_id=settings['client_id'], response_type='code', redirect_uri=callback_url,
                  scope='openid profile email groups', state=state, nonce=nonce,
                  code_challenge=challenge, code_challenge_method='S256')
    result = RedirectResponse(oidc['authorization_endpoint'] + '?' + urlencode(params))
    result.set_cookie('jarvis_login', state, path=LOGIN_PATH, secure=True, httponly=True, samesite='lax', max_age=300)
    return result


@router.get('/auth/callback')
def callback(request: Request, state: str, code: str):
    settings = issuer_settings()
    if not secrets.compare_digest(state.encode(), request.cookies.get('jarvis_login', '').encode()):
        raise HTTPException(401, 'Invalid sign-in state')
    flow = db.logins.find_one_and_delete({'_id': digest(state), 'expires': {'$gt': now()},
                                          'revision': settings['session_revision']})
    if not flow:
        raise HTTPException(401, 'Expired sign-in')
    oidc = discover(settings['issuer'])
    form = {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': callback_url,
            'code_verifier': decrypt(flow['verifier'])}
    methods = oidc.get('token_endpoint_auth_methods_supported', ['client_secret_basic'])
    if not isinstance(methods, list) or not all(isinstance(m, str) for m in methods):
        raise HTTPException(502, 'Invalid OIDC client authentication metadata')
    secret = cfg.oidc_client_secret.get_secret_value()
    auth = None
    # Select once before exchanging the single-use authorization code.
    if 'client_secret_basic' in methods:
        auth = (settings['client_id'], secret)
    elif 'client_secret_post' in methods:
        form.update(client_id=settings['client_id'], client_secret=secret)
    else:
        raise HTTPException(400, 'Unsupported OIDC client authentication')
    try:
        response = httpx.post(oidc['token_endpoint'], data=form, auth=auth,
                              verify=oidc_tls(), follow_redirects=False, trust_env=False, timeout=10)
    except httpx.RequestError:
        raise HTTPException(503, 'OIDC token endpoint unavailable. Start a new sign-in.') from None
    rejection = ('OIDC token exchange rejected. Check the client authentication method, '
                 'client ID, secret and redirect URI, then start a new sign-in.')
    if response.status_code != 200:
        raise HTTPException(502, rejection)
    try:
        tokens = response.json()
    except ValueError:
        raise HTTPException(502, 'Invalid OIDC token response. Expected JSON from the token endpoint.') from None
    if isinstance(tokens, dict) and 'error' in tokens:
        raise HTTPException(502, rejection)
    token = tokens.get('id_token') if isinstance(tokens, dict) else None
    if not isinstance(token, str) or not token.strip():
        raise HTTPException(502, 'Missing or invalid OIDC ID token. Check the openid scope and client settings.')
    try:
        keys = jwt.PyJWKSet.from_dict(httpx.get(
            oidc['jwks_uri'], verify=oidc_tls(), trust_env=False, follow_redirects=False, timeout=8).raise_for_status().json())
        key = keys[jwt.get_unverified_header(token)['kid']]
        claims = jwt.decode(token, key.key, algorithms=['RS256', 'ES256'],
                            issuer=settings['issuer'], audience=settings['client_id'],
                            options={'require': ['sub', 'exp', 'iat', 'email', 'nonce']})
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise HTTPException(401, 'Invalid OIDC ID token. Check issuer, audience and signing keys.') from None
    if (not isinstance(claims['sub'], str) or not claims['sub'] or not isinstance(claims['email'], str)
            or not claims['email'].strip() or claims['nonce'] != flow['nonce']
            or claims.get('azp', settings['client_id']) != settings['client_id']):
        raise HTTPException(401, 'Unverified identity')
    sid = secrets.token_urlsafe(48)

    def sign_in(session):
        uid = oidc_login(settings['issuer'], claims['sub'], claims['email'], session)
        db.users.update_one({'_id': uid}, {'$set': {
            'org_id': cfg.org_id, 'profile': encrypt(dict(email=normalize_email(claims['email']),
                                                          name=claims.get('name') or claims['email']))}},
            upsert=True, session=session)
        administrator = False
        if settings['issuer'] == cfg.oidc_issuer:
            groups = claims.get('groups')
            if not isinstance(groups, list) or not all(isinstance(g, str) and g.strip() and len(g) <= 512 for g in groups):
                groups = []
            expires = min(now() + timedelta(hours=8), datetime.fromtimestamp(claims['exp'], timezone.utc))
            administrator = cfg.oidc_admin_group in groups
            db.memberships.replace_one({'_id': uid}, Membership(_id=uid,
                org=cfg.org_id, issuer=settings['issuer'], revision=settings['revision'],
                verified_at=now().isoformat(),
                administrator=administrator,
                expires=expires), upsert=True, session=session)
        db.sessions.insert_one(Session(_id=digest(sid), user=uid, org=cfg.org_id,
                                    administrator=administrator,
                                    revision=settings['session_revision'], expires=now() + timedelta(hours=8)), session=session)

    with mongo.start_session() as session:
        session.with_transaction(sign_in)
    suffix = '?' + urlencode({'platform': flow['platform']}) if flow.get('platform') else ''
    result = RedirectResponse(cfg.public_url + '/' + suffix, status_code=303)
    result.delete_cookie('jarvis_login', path=LOGIN_PATH, secure=True, httponly=True)
    access = tokens.get('access_token')
    ttl = tokens.get('expires_in', 28800)
    sealed = ''
    if (isinstance(access, str) and access and isinstance(tokens.get('token_type'), str)
            and tokens['token_type'].lower() == 'bearer' and type(ttl) is int and ttl > 0
            and settings['issuer'] == cfg.oidc_issuer and oidc.get('userinfo_endpoint')):
        sealed = encrypt(dict(access=access, session=digest(sid), issuer=settings['issuer'],
            revision=settings['session_revision'], endpoint=digest(oidc['userinfo_endpoint']),
            expires=now().timestamp() + min(ttl, 28800))).decode('ascii')
    if sealed and len(sealed) <= 3800:
        result.set_cookie(RESOURCE_COOKIE, sealed, path=RESOURCE_PATH, secure=True,
                          httponly=True, samesite='strict')
    else:
        result.delete_cookie(RESOURCE_COOKIE, path=RESOURCE_PATH, secure=True, httponly=True, samesite='strict')
    if cfg.local_chat_origin:
        result.delete_cookie('jarvis', path='/api/v1', secure=True, httponly=True)
    result.set_cookie('jarvis', sid, path=SESSION_PATH, secure=True, httponly=True, samesite='lax', max_age=28800)
    return result


@router.post('/auth/logout', status_code=204)
def logout(request: Request, response: Response):
    db.sessions.delete_one({'_id': digest(request.cookies.get('jarvis', ''))})
    response.delete_cookie('jarvis', path=SESSION_PATH, secure=True, httponly=True)
    if cfg.local_chat_origin:
        response.delete_cookie('jarvis', path='/api/v1', secure=True, httponly=True)
    response.delete_cookie(RESOURCE_COOKIE, path=RESOURCE_PATH, secure=True, httponly=True, samesite='strict')


def resource_groups(request: Request, user=Depends(current)):
    # Never return or cache these claims in /me, sessions, or onboarding.
    settings = issuer_settings()
    try:
        grant = decrypt(request.cookies.get(RESOURCE_COOKIE, '').encode())
    except (InvalidToken, ValueError, TypeError):
        raise HTTPException(401, 'Sign in again to access the catalog') from None
    if (grant['session'] != digest(request.cookies.get('jarvis', ''))
            or grant['issuer'] != settings['issuer'] or grant['issuer'] != cfg.oidc_issuer
            or grant['revision'] != settings['session_revision'] or grant['expires'] <= now().timestamp()):
        raise HTTPException(401, 'Sign in again to access the catalog')
    try:
        endpoint = discover(settings['issuer'])['userinfo_endpoint']
        http_url(endpoint)
        if settings['issuer'].startswith('https://') and not endpoint.startswith('https://'):
            raise HTTPException(502, 'Insecure UserInfo endpoint')
        if digest(endpoint) != grant['endpoint']:
            raise HTTPException(403, 'Identity provider changed')
        result = httpx.get(endpoint, headers={'Authorization': 'Bearer ' + grant['access'],
            'Cache-Control': 'no-cache, no-store', 'Accept': 'application/json'},
            verify=oidc_tls(), trust_env=False, follow_redirects=False, timeout=8)
        if result.status_code in (401, 403):
            raise HTTPException(result.status_code, 'Current identity unavailable')
        result.raise_for_status()
        claims = result.json()
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(503, 'Current group lookup unavailable') from None
    if not isinstance(claims, dict):
        raise HTTPException(403, 'Unverified identity')
    subject, groups = claims.get('sub'), claims.get('groups')
    if (not isinstance(subject, str) or not subject
            or claims.get('iss', settings['issuer']) != settings['issuer']
            or not bound(user['id'], ('oidc', settings['issuer']), subject)
            or not isinstance(groups, list)
            or any(not isinstance(g, str) or not g.strip() or len(g) > 512 for g in groups)):
        raise HTTPException(403, 'Current group membership unavailable')
    return user['id'], list(set(groups))
