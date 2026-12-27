"""Issue connector session grants inside the authorized configuration transaction."""
from datetime import timedelta
import hmac

from fastapi import HTTPException
from jarvis_common.connector_credentials import seal

from jarvis.core import cfg, db, digest, now


def revoke_credential(entry, session):
    if entry and entry.get('credential_id'):
        ids = [entry['credential_id']]
        if entry['platform'] == 'slack':
            ids.append(digest('slack-app', entry['credential_id']))
        db.connector_credentials.delete_many({'_id': {'$in': ids}}, session=session)


def version(entry):
    key = cfg.connector_credential_keys[entry['platform']].get_secret_value()
    return hmac.digest(key.encode(), b'jarvis-connector-id-v1:' + entry['_id'].encode()
                       + entry['settings'], 'sha256').hex()


def issue(entry, settings, session):
    platform = entry['platform']
    key = cfg.connector_credential_keys.get(platform)
    secret = settings.pop('password' if platform in ('jabber', 'teams') else 'token', None)
    if not key or not secret:
        raise HTTPException(403, 'Missing service credential')
    credential_id = version(entry)
    refs = {'credential_id': credential_id}
    secrets = {credential_id: secret}
    if platform == 'slack':
        app_id = digest('slack-app', credential_id)
        refs['app_credential_id'] = app_id
        secrets[app_id] = settings.pop('app_token')

    instant = now()
    selector = {'_id': entry['_id'], 'org': cfg.org_id, 'settings': entry['settings']}
    if entry.get('credential_id') != credential_id:
        revoke_credential(entry, session)
    else:
        fresh = {'org': cfg.org_id, 'uid': {'$exists': False},
                 'expires_at': {'$gt': instant + timedelta(seconds=45),
                                '$lte': instant + timedelta(seconds=60)}}
        if all(db.connector_credentials.find_one(dict(fresh, _id=ref), {'_id': 1}, session=session)
               for ref in secrets):
            return refs
        # TTL may have removed the grant already. Force a write on the configuration
        # so concurrent edits/removals conflict even when there is no grant to delete.
        db.channel_services.update_one(selector, {'$unset': {'credential_id': ''}}, session=session)

    if not db.channel_services.update_one(selector, {'$set': {'credential_id': credential_id}},
                                          session=session).matched_count:
        raise HTTPException(409, 'Refresh service configuration')
    for ref, value in secrets.items():
        grant = seal(platform, ref, key.get_secret_value(), value)
        grant.update(org=cfg.org_id, expires_at=instant + timedelta(seconds=60))
        db.connector_credentials.replace_one({'_id': ref}, grant, upsert=True, session=session)
    return refs
