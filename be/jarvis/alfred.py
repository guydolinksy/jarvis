"""Device authorization and entry points for the paired-device connector."""
from fastapi import HTTPException

from .core import cfg, db, decrypt, digest
from .enrollment import active_account
from .skills.alfred_transcript.scripts.receipt import inbound as inbound


def paired(uid, device_id, session=None):
    return db.alfred_devices.find_one({'_id': device_id, 'org': cfg.org_id, 'uid': uid,
        'created_at': {'$exists': True}, 'expires': {'$exists': False}}, {'_id': 1}, session=session)


def target(item, uid, session=None):
    device_id = item['config_id']
    if item['org'] != cfg.org_id or item['platform'] != 'alfred' or not paired(uid, device_id, session):
        return None
    link = db.dm_channels.find_one({'_id': item['channel'], 'config_id': device_id,
        'sender': digest(uid), 'epoch': item['epoch'], 'cid': item['cid']}, session=session)
    account, email = active_account(uid, session)
    if not link or not account or not email:
        return None
    route = decrypt(link['target'])
    if (route['uid'] == uid and route['owner'] == account['owner']
            and route['cid'] == item['cid'] and route['epoch'] == item['epoch']
            and route.get('channel') == item['channel'] and route.get('receipt') == item['_id']):
        return route
    return None


def artifact_get(uid, args):
    from alfred_connector import artifact_get as read
    if (not isinstance(args, dict) or set(args) != {'id'} or not isinstance(args['id'], str)
            or not args['id'].strip() or len(args['id']) > 512):
        raise HTTPException(422, 'Expected one artifact ID')
    return read(uid, args['id'])
