"""One encrypted, short-lived Mongo document per worker grant."""
import json
import secrets
from datetime import timedelta

from jarvis_common.connector_credentials import seal

from .core import cfg, db, now


def publish(platform, uid, payload, session):
    credential_id = secrets.token_hex(32)
    key = cfg.connector_credential_keys[platform].get_secret_value()
    document = seal(platform, credential_id, key, json.dumps(payload))
    document.update(org=cfg.org_id, uid=uid, expires_at=now() + timedelta(seconds=60))
    db.connector_credentials.insert_one(document, session=session)
    return credential_id
