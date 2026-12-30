"""Check the service identity and manage owner-bound personal tokens."""
import http.client
import re

from fastapi import HTTPException

from jarvis.adapters import mattermost
from jarvis.core import cfg, decrypt, events
from jarvis.mattermost import LOCAL_SITES, site_url


def request(site, path, token, data=None):
    try:
        return mattermost.request(site, path, token, data, local=site in LOCAL_SITES)
    except mattermost.UnsupportedDestination:
        raise HTTPException(422, 'Unsupported Mattermost destination') from None
    except mattermost.Rejected as exc:
        if exc.status == 429:
            raise HTTPException(429, 'Mattermost rate limit reached. Try again later.') from None
        if exc.status in (400, 401, 403):
            raise HTTPException(422, 'Mattermost rejected authorization') from None
        raise ValueError('Unexpected response') from None


def verify(base_url, token):
    try:
        site = site_url(base_url)
    except ValueError:
        raise HTTPException(422, 'Invalid Mattermost site') from None
    value = token.get_secret_value()
    if not re.fullmatch(r'[!-~]+', value):
        raise HTTPException(422, 'Invalid Mattermost token')
    try:
        account, _ = request(site, 'users/me', value)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise HTTPException(502, 'Mattermost verification unavailable') from None
    if (not isinstance(account, dict) or not isinstance(account.get('id'), str)
            or not re.fullmatch('[a-z0-9]{26}', account['id'])
            or not isinstance(account.get('username'), str) or not account['username'].strip()):
        raise HTTPException(502, 'Invalid Mattermost account response')
    if account.get('delete_at'):
        raise HTTPException(422, 'Mattermost account is inactive')
    return site, dict(user_id=account['id'], username=account['username'])


def post(site, path, token, data):
    try:
        site = site_url(site)
        return request(site, path, token, data)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise HTTPException(502, 'Mattermost authorization unavailable') from None


def generate(site, email, login):
    from jarvis_common.codec import normalize_email
    payload = dict(login_id=login.login_id, password=login.password.get_secret_value())
    if login.mfa_token:
        payload['token'] = login.mfa_token.get_secret_value()
    account, session = post(site, 'users/login', None, payload)
    if not session or not re.fullmatch('[!-~]{1,8192}', session):
        raise HTTPException(422, 'Mattermost login required')
    try:
        if (not email or not isinstance(account, dict) or account.get('delete_at')
                or account.get('is_bot') or account.get('email_verified') is not True
                or normalize_email(account.get('email')) != email
                or not isinstance(account.get('id'), str) or not re.fullmatch('[a-z0-9]{26}', account['id'])):
            raise HTTPException(403, 'Sign in with your own verified Mattermost account')
        uid = account['id']
        pat, _ = post(site, 'users/' + uid + '/tokens', session, {'description': f'{cfg.site_name} personal sync'})
        if (not isinstance(pat, dict) or pat.get('user_id') != uid
                or not isinstance(pat.get('id'), str) or not re.fullmatch('[a-z0-9]{26}', pat['id'])
                or not isinstance(pat.get('token'), str) or not re.fullmatch('[!-~]{1,8192}', pat['token'])):
            raise HTTPException(502, 'Invalid personal token response')
        return uid, dict(token=pat['token'], pat_id=pat['id'])
    finally:
        try:
            post(site, 'users/logout', session, {})
        except HTTPException:
            pass


def revoke(row):
    if not row or row['platform'] != 'mattermost' or not row.get('continuous'):
        return
    credentials = decrypt(row['credentials'])
    try:
        post(decrypt(row['config'])['base_url'], 'users/tokens/revoke', credentials['token'],
             {'token_id': credentials['pat_id']})
    except HTTPException:
        events.add(1, {'operation': 'mattermost_revoke_unconfirmed'})
