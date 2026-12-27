"""Ordered import and authorized retrieval of Alfred originals."""
import re
from uuid import uuid4

from fastapi import HTTPException


def upload(device, items):
    from jarvis.imports import put_artifact

    ids = [None] * len(items)
    result = {'ids': ids}
    errors = []
    for index, item in enumerate(items):
        key = 'alfred-' + uuid4().hex
        try:
            put_artifact(device, key, item.metadata, item.data)
        except HTTPException as exc:
            if exc.status_code == 503:
                # Null without an error index tells Alfred the write is uncertain.
                continue
            if exc.status_code not in (409, 422):
                raise
            errors.append({'index': index, 'error': 'Artifact not stored'})
        else:
            ids[index] = key

    if errors:
        result['errors'] = errors
    return result


def artifact_get(uid, artifact_id):
    """BE verifies the live grant, expiry and paired source before returning the original."""
    from jarvis.imports import get_artifact

    if (not isinstance(uid, str) or not uid or not isinstance(artifact_id, str)
            or not re.fullmatch(r'alfred-[0-9a-f]{32}', artifact_id)):
        raise HTTPException(404, 'Artifact unavailable')
    return get_artifact(uid, artifact_id)
