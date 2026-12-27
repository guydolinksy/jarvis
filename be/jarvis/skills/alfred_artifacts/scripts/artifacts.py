"""Publish and retrieve paired-device artifacts under current source grants."""
import json
import re

from fastapi import HTTPException

from jarvis.core import cfg


def put_artifact(device, key, metadata, data):
    from jarvis.alfred import paired
    from jarvis.imports import resources, write

    uid = device['uid']

    def check():
        if device['org'] != cfg.org_id or not paired(uid, device['_id']):
            raise HTTPException(403, 'Device unavailable')

    check()
    if not re.fullmatch('alfred-[0-9a-f]{32}', key):
        raise HTTPException(422, 'Invalid artifact id')
    body = dict(source_id='alfred:' + device['_id'], record_id=key, provenance=metadata,
                content=json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')),
                access=dict(users=[uid], resolved=True), operation='upsert', source_version=1)
    with resources() as stores:
        write(stores, key, body, [uid], check=check, scope={'platform': 'alfred', 'device': device['_id']})
        check()


def get_artifact(uid, artifact_id, device_id=None):
    from jarvis.imports import authorized, current, resources
    from jarvis.record_access import Access

    missing = HTTPException(404, 'Artifact unavailable')
    if not re.fullmatch('alfred-[0-9a-f]{32}', artifact_id):
        raise missing
    with resources() as stores:
        entry = current(stores[0], artifact_id)
        item = authorized(stores, entry, Access(uid)) if entry else None
        if not item or item[0] != 'alfred' or device_id and item[1]['source_id'] != 'alfred:' + device_id:
            raise missing
        return dict(id=artifact_id, metadata=item[1]['provenance'], data=json.loads(item[1]['content']))
