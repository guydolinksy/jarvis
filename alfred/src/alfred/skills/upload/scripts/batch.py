"""Claim once and settle every claimed position, including on cancellation."""
import httpx

from ....jarvis import post_batch


async def upload(queue, device_key, origin, token, transcript):
    rows = queue.take(device_key, transcript)
    if not rows:
        return
    ids = [None] * len(rows)
    failed = set()
    try:
        response = await post_batch(origin, token, transcript, [body for _, body in rows])
        if response.status_code in (400, 401, 403, 413, 422):
            failed = set(range(len(rows)))
        response.raise_for_status()
        result = response.json()
        received = result['ids']
        if not isinstance(received, list) or len(received) != len(rows):
            raise ValueError()
        confirmed = [v for v in received if v is not None]
        if (any(not isinstance(v, str) or not v for v in confirmed)
                or len(set(confirmed)) != len(confirmed)):
            raise ValueError()
        ids = received
        failed = {error['index'] for error in result.get('errors', [])}
    except (httpx.ConnectError, httpx.ConnectTimeout):
        failed = set(range(len(rows)))
        raise
    finally:
        queue.finish(device_key, rows, ids, failed)
