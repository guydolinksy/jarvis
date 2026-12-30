"""Claim once and settle every claimed position, including on cancellation."""
import httpx

from ....jarvis import post_batch
from ...collection.scripts.collector import transcript_id, valid_file


async def upload(queue, device_key, origin, token, transcript):
    rows = queue.take(device_key, transcript)
    if not rows:
        return
    ids = [None] * len(rows)
    failed = set()
    try:
        if transcript:
            expected = transcript_id(rows[0][1])
            if len(rows) != 1 or expected is None:
                raise ValueError('Expected one transcript with a valid metadata.transcript_id')
        elif not all(valid_file(body) for _, body in rows):
            raise ValueError('Expected metadata.original_path and a positive metadata.file_revision')
        response = await post_batch(origin, token, transcript, [body for _, body in rows])
        if response.status_code in (400, 401, 403, 413, 422):
            failed = set(range(len(rows)))
        response.raise_for_status()
        result = response.json()
        received = result['ids']
        if not isinstance(received, list) or len(received) != len(rows):
            raise ValueError()
        if any(not isinstance(v, str) or not v for v in received if v is not None):
            raise ValueError('Invalid upload ID')
        if transcript and received[0] is not None and received[0] != expected:
            raise ValueError('Transcript response ID differs from metadata.transcript_id')
        if not transcript:
            by_path, by_id = {}, {}
            for (_, body), remote in zip(rows, received):
                if remote is None:
                    continue
                path = body['metadata']['original_path']
                if by_path.setdefault(path, remote) != remote or by_id.setdefault(remote, path) != path:
                    raise ValueError('Inconsistent artifact IDs for original paths')
        failed = {error['index'] for error in result.get('errors', [])}
        ids = received
    except (httpx.ConnectError, httpx.ConnectTimeout):
        failed = set(range(len(rows)))
        raise
    finally:
        queue.finish(device_key, rows, ids, failed)
