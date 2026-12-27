"""Private, single-attempt delivery using the authenticated owner's personal grant."""
import re

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import PyMongoError

from . import channels, mail, mining
from .connector_secrets import publish
from .core import cfg, db, decrypt, mongo
from .identity import bound, directory_email, policy_namespace

private = APIRouter()
ERRORS = {403: 'forbidden', 501: 'unsupported', 422: 'invalid', 503: 'unavailable', 502: 'uncertain'}


def binding(uid, platform, config_id, channel, session=None):
    mining.authorize(uid, platform, session)
    key = channels.service_key(platform, config_id)
    grant = {'_id': mining.identity(uid, platform, config_id), 'org': cfg.org_id, 'uid': uid, 'platform': platform}
    if platform in ('mattermost', 'email'):
        grant['config_id'] = config_id
    row = db.mining.find_one(grant, {'credentials': 1, 'config': 1}, session=session)
    if not row:
        return None
    credentials = decrypt(row['credentials'])
    config = decrypt(row['config'])
    if platform == 'email':
        mail.mailbox(channel)
        if (config.get('config_id') != config_id or config.get('allow_send') is not True
                or type(config.get('smtp_inherit')) is not bool or not mail.current_binding(uid, config, session)):
            return None
        password = mail.password(credentials.get('password' if config['smtp_inherit'] else 'smtp_password'))
        return {k: config[k] for k in ('smtp_host', 'smtp_port', 'username')}, {'password': password}

    credentials.pop('pat_id', None)
    config = mining.validate(platform, config, credentials, uid=uid, stored=True, session=session)
    peer = config.get('user_id')
    if (not isinstance(peer, str) or not re.fullmatch(channels.PATTERNS[platform], peer)
            or channel not in config['channel_ids']):
        return None

    service = db.channel_services.find_one(key, session=session)
    route = db.channel_routes.find_one(key, session=session)
    email = directory_email(uid, session)
    if not service or not route or not email:
        return None
    settings = decrypt(service['settings'])
    policy = decrypt(route['policy'])
    instance, account = channels.scope(platform, settings)
    if (not channels.trusted(platform, settings) or peer == account
            or policy != dict(platform=platform, config_id=config_id, instance=instance, account=account)
            or (platform == 'slack' and config['team_id'] != instance)
            or (platform == 'mattermost' and (config['config_id'] != config_id
                                              or config['identity'] != service['identity']))):
        return None
    matches = channels.mapped(route, {uid: email})
    if (set(matches) != {peer} or matches[peer]['uid'] != uid
            or not bound(uid, policy_namespace(policy), peer, session)):
        return None
    return config, credentials


class PersonalRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    user_id: str = Field(min_length=1, max_length=512)
    config_id: str = Field(min_length=1, max_length=512)
    channel: str = Field(min_length=1, max_length=512)


@private.post('/workers/{platform}/personal')
def personal(data: PersonalRequest, platform=Depends(mining.worker)):
    with mongo.start_session() as session, session.start_transaction():
        try:
            verified = binding(data.user_id, platform, data.config_id, data.channel, session)
        except (HTTPException, InvalidToken, ValueError, TypeError, KeyError, AttributeError):
            verified = None
        if not verified:
            raise HTTPException(403, 'Personal sender unavailable')
        config, credentials = verified
        payload = dict(data.model_dump(), config=config, credentials=credentials, allow_send=True)
        return {'credential_id': publish(platform, data.user_id, payload, session)}


def send_as_user(uid: str, platform: str, config_id: str, channel: str, text: str):
    """Pass uid from authenticated context only. Return (status, safe response)."""
    if (not all(isinstance(value, str) and value.strip() for value in (uid, platform, config_id, channel, text))
            or len(text) > 4000):
        return 422, {'error': 'invalid'}
    if platform not in ('slack', 'mattermost', 'email'):
        return 501, {'error': 'unsupported'}
    origin = cfg.personal_send_urls.get(platform)
    if not origin:
        return 503, {'error': 'unavailable'}
    try:
        verified = binding(uid, platform, config_id, channel)
    except HTTPException:
        verified = None
    except (InvalidToken, KeyError, TypeError, ValueError, AttributeError, PyMongoError):
        return 503, {'error': 'unavailable'}
    if not verified:
        return 403, {'error': 'forbidden'}
    payload = dict(user_id=uid, config_id=config_id, channel=channel, text=text)
    try:
        response = httpx.post(origin + '/send', json=payload,
                              follow_redirects=False, trust_env=False, timeout=30)
        result = response.json()
        status = response.status_code
        if status in ERRORS and result == {'error': ERRORS[status]}:
            return status, result
        if status == 200 and isinstance(result, dict) and set(result) == {'message_id'}:
            receipt = result['message_id']
            if isinstance(receipt, str) and receipt.strip():
                return 200, result
    except (httpx.HTTPError, ValueError, TypeError):
        pass
    return 502, {'error': 'uncertain'}
