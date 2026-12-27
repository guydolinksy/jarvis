"""Authorize standalone collector writes independently of device pairing."""
from fastapi import HTTPException
from jarvis_common.codec import normalize_email

from jarvis.core import cfg, count, db, digest
from jarvis.identity import directory_email
from jarvis.mining import authorize, identity


def key(uid, platform):
    return {'org': cfg.org_id, '_id': uid if platform == 'jabber' else identity(uid, platform)}


def ingest(platform, data, token_hash):
    from jarvis.imports import resources, write

    def checked():
        owner = db.alfred.find_one({'org': cfg.org_id, 'token_hash': token_hash})
        if not owner or owner.get('platform', 'jabber') != platform:
            raise HTTPException(403, 'Invalid upload token')
        uid = owner.get('uid', owner['_id'])
        authorize(uid, platform)
        if platform == 'outlook' and (owner['_id'] != identity(uid, platform)
                or normalize_email(data.provenance.get('mailbox')) != directory_email(uid)):
            raise HTTPException(403, 'Outlook mailbox does not match the token owner')
        return uid, owner.get('grant_epoch')

    uid, epoch = checked()
    source = 'mining:' + platform + ':' + uid
    body = dict(data.model_dump(), operation='upsert', source_id=source, source_version=1, grant_epoch=epoch,
                access={'resolved': True, 'users': [uid]})
    with resources() as stores:
        status = write(stores, digest(cfg.org_id, source, epoch, data.record_id), body, [uid],
                       scope={'platform': platform, 'epoch': epoch, 'grant': key(uid, platform)['_id']}, check=checked)
        checked()
    count('duplicates' if status == 'duplicate' else 'accepted')
    return {'status': status}
