"""Ordered import and authorized retrieval of Alfred originals."""
import re

from fastapi import HTTPException

# Only these fixed BE validation messages are safe to return to the desktop.
FILE_ERRORS = (
    'Unexpected transcript_id on ordinary file',
    'Expected an absolute original_path',
    'Expected a positive signed 64-bit file_revision',
)


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r'alfred-[0-9a-f]{32}', value) is not None


def upload(device, items, *, transcript_id=None):
    from jarvis.imports import put_artifact

    if transcript_id is not None and (len(items) != 1 or not valid_id(transcript_id)
                                      or items[0].metadata.get('transcript_id') != transcript_id):
        raise HTTPException(422, 'Invalid transcript ID')
    ids = [None] * len(items)
    result = {'ids': ids}
    errors = []
    for index, item in enumerate(items):
        try:
            # None delegates file identity and revision checks to BE.
            stored_id = put_artifact(device, transcript_id, item.metadata, item.data)
        except HTTPException as exc:
            if exc.status_code == 503:
                # Null without an error index tells Alfred the write is uncertain.
                continue
            if exc.status_code not in (409, 422):
                raise
            error = 'Artifact not stored'
            if exc.status_code == 409:
                error = 'Transcript ID conflict' if transcript_id is not None else 'File revision conflict'
            elif transcript_id is None and exc.detail in FILE_ERRORS:
                error = exc.detail
            errors.append({'index': index, 'error': error})
        else:
            if transcript_id is None and not valid_id(stored_id):
                raise HTTPException(502, 'Invalid file artifact ID returned by imports')
            ids[index] = transcript_id if transcript_id is not None else stored_id

    if errors:
        result['errors'] = errors
    return result


def artifact_get(uid, artifact_id):
    """BE verifies the live grant, expiry and paired source before returning the original."""
    from jarvis.imports import get_artifact

    if not isinstance(uid, str) or not uid or not valid_id(artifact_id):
        raise HTTPException(404, 'Artifact unavailable')
    return get_artifact(uid, artifact_id)
