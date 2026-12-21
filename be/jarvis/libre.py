"""One short-lived owner authorization per native LibreChat request."""
import re

import httpx
import jwt

from .core import cfg, now


class Denied(Exception):
    pass


def issue(email):
    if not cfg.jibre_url or not cfg.jibre_token or not cfg.librechat_internal_url:
        raise RuntimeError('Missing private chat configuration')
    response = httpx.post(cfg.jibre_url + '/v1/token',
        headers={'Authorization': 'Bearer ' + cfg.jibre_token.get_secret_value()},
        json={'email': email},
        trust_env=False, follow_redirects=False, timeout=10)
    if response.status_code in (401, 403, 409, 422):
        raise Denied
    if response.status_code != 200:
        raise RuntimeError('Owner authorization unavailable')
    data = response.json()
    owner_id = data.get('owner_id') if isinstance(data, dict) else None
    if not isinstance(owner_id, str) or not re.fullmatch('[a-f0-9]{24}', owner_id):
        raise Denied
    token, ttl = data.get('access_token'), data.get('expires_in')
    if (type(ttl) is not int or ttl != 60 or not isinstance(token, str)
            or not re.fullmatch(r'[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43}', token)
            or token == cfg.jibre_token.get_secret_value()):
        raise Denied
    # Check the trusted issuer's response for consistency. Only LibreChat
    # verifies the signature. These claims never establish a Jarvis identity.
    try:
        decoded = jwt.decode_complete(token, options={'verify_signature': False})
    except (jwt.InvalidTokenError, ValueError, RecursionError):
        raise Denied from None
    claims = decoded['payload']
    issued, expires = claims.get('iat'), claims.get('exp')
    issued_ms = claims.get('issuedAtMs')
    if (decoded['header'].get('alg') != 'HS256' or claims.get('id') != owner_id
            or type(issued) is not int or type(expires) is not int
            or type(issued_ms) is not int or issued_ms // 1000 != issued
            or expires - issued != ttl or not issued <= now().timestamp() < expires):
        raise Denied
    return owner_id, token


def authorization(owner_id, email):
    actual, token = issue(email)
    if actual != owner_id:
        raise Denied
    return {'Authorization': 'Bearer ' + token}
