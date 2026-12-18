"""One short-lived owner authorization per native LibreChat request."""
import re

import httpx

from .core import cfg


class Denied(Exception):
    pass


def authorization(owner_id, subject, purpose):
    if not cfg.librechat_api_url or not cfg.jibre_url or not cfg.jibre_token:
        raise RuntimeError('Missing private LibreChat configuration')
    response = httpx.post(cfg.jibre_url + '/v1/token',
        headers={'Authorization': 'Bearer ' + cfg.jibre_token.get_secret_value()},
        json=dict(owner_id=owner_id, subject=subject, purpose=purpose),
        trust_env=False, follow_redirects=False, timeout=10)
    if response.status_code in (401, 403, 409, 422):
        raise Denied
    if response.status_code != 200:
        raise RuntimeError('Owner authorization unavailable')
    data = response.json()
    token, ttl = data.get('access_token'), data.get('expires_in')
    if (type(ttl) is not int or not 0 < ttl <= 60 or not isinstance(token, str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token)
            or token == cfg.jibre_token.get_secret_value()):
        raise Denied
    return {'Authorization': 'Bearer ' + token}
