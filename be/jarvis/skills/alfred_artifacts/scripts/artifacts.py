"""Publish and retrieve paired-device artifacts under current source grants."""
import json
from pathlib import PurePosixPath, PureWindowsPath
import re

from fastapi import HTTPException

from jarvis.core import cfg, digest


def file_identity(device, metadata):
    path = metadata.get('original_path')
    version = metadata.get('file_revision')
    if 'transcript_id' in metadata:
        raise HTTPException(422, 'Unexpected transcript_id on ordinary file')
    if (not isinstance(path, str) or not path.strip() or '\x00' in path
            or not (PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute())):
        raise HTTPException(422, 'Expected an absolute original_path')
    if type(version) is not int or not 1 <= version <= 2**63 - 1:
        raise HTTPException(422, 'Expected a positive signed 64-bit file_revision')
    # Parse only for validation. The exact supplied spelling identifies the file.
    return digest('alfred-file', cfg.org_id, device['uid'], device['_id'], path), version


def put_artifact(device, key, metadata, data):
    from jarvis.alfred import paired
    from jarvis.imports import resources, write

    uid = device['uid']

    def check():
        if device['org'] != cfg.org_id or not paired(uid, device['_id']):
            raise HTTPException(403, 'Device unavailable')

    check()
    scope = {'platform': 'alfred', 'device': device['_id']}
    version = 1
    if key is None:
        identity, version = file_identity(device, metadata)
        scope['file_identity'] = identity
        key = 'alfred-' + identity[:32]
    elif not isinstance(key, str) or not re.fullmatch('alfred-[0-9a-f]{32}', key):
        raise HTTPException(422, 'Invalid artifact id')
    # The version fingerprint sees content as a string. Object order is not part of JSON identity.
    body = dict(source_id='alfred:' + device['_id'], record_id=key, provenance=metadata,
                content=json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')),
                access=dict(users=[uid], resolved=True), operation='upsert', source_version=version)
    with resources() as stores:
        write(stores, key, body, [uid], check=check, scope=scope)
        check()
    return key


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
