"""Submit one private review for a confirmed single-item import."""
from fastapi import HTTPException

from jarvis.core import db, mongo

from ...artifacts.scripts.workflow import upload
from ...pairing.scripts.workflow import active_scope


def _lock(device, session):
    # A concurrent revoke/delete conflicts with this write and forces reauthorization.
    result = db.alfred_devices.update_one(
        active_scope(device['uid'], device['_id']), {'$inc': {'upload_revision': 1}}, session=session)
    if not result.matched_count:
        raise HTTPException(403, 'Permission denied')


def submit(device, items):
    if len(items) != 1:
        raise HTTPException(422, 'Expected one transcript')
    result = upload(device, items)
    artifact_id = result['ids'][0]
    if artifact_id is None:
        return result

    from jarvis.alfred import inbound

    # A transaction retry must not repeat the external upload.
    def commit(session):
        _lock(device, session)
        return inbound(device, artifact_id, items[0].metadata, session)

    with mongo.start_session() as session:
        result.update(session.with_transaction(commit))
    return result
