"""Submit one private review for a confirmed single-item import."""
import json

from fastapi import HTTPException

from jarvis.core import db, mongo

from ...artifacts.scripts.workflow import upload, valid_id
from ...pairing.scripts.workflow import active_scope, live_credential

# BE's 100,000-character inbound limit includes 213 characters of text and ID.
MAX_METADATA_CHARS = 100_000 - 213


def _lock(device, session):
    # A concurrent revoke/delete conflicts with this write and forces reauthorization.
    result = db.alfred_devices.update_one(
        {**active_scope(device['uid'], device['_id']), **live_credential(),
         'token_hash': device['token_hash']}, {'$inc': {'upload_revision': 1}}, session=session)
    if not result.matched_count:
        raise HTTPException(403, 'Permission denied')


def submit(device, items):
    if len(items) != 1:
        raise HTTPException(422, 'Expected one transcript')
    metadata = items[0].metadata
    transcript_id = metadata.get('transcript_id')
    if not valid_id(transcript_id):
        raise HTTPException(422, 'Expected metadata.transcript_id matching ^alfred-[0-9a-f]{32}$')
    try:
        quoted = json.dumps(metadata, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        if len(quoted) > MAX_METADATA_CHARS:
            raise HTTPException(422, 'Transcript metadata too large')
        quoted.encode('utf-8')
    except (ValueError, RecursionError):
        raise HTTPException(422, 'Invalid transcript metadata') from None

    result = upload(device, items, transcript_id=transcript_id)
    artifact_id = result['ids'][0]
    if artifact_id is None:
        return result

    from jarvis.alfred import inbound

    # A transaction retry must not repeat the external upload.
    def commit(session):
        _lock(device, session)
        return inbound(device, artifact_id, metadata, session)

    with mongo.start_session() as session:
        result.update(session.with_transaction(commit))
    return result
