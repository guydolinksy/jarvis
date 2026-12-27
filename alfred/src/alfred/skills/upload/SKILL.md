---
name: upload
description: Deliver staged artifacts and completed transcripts to the paired Jarvis device.
---

Core resolves the enabled destination and fetches its OS credential before
`scripts/batch.py` claims any items. Drain ordinary items first, then transcripts.
Use queue order within each kind. Send at most 32 ordinary items to ingest
or one transcript to transcript. Always send an array of metadata and data pairs.

Accept only a matching count of positional IDs with nonempty unique confirmed
strings. Release a body only on confirmation. Mark explicit item rejections,
HTTP 400, 401, 403, 413, 422 and connection establishment failures as failed.
Only the owner's retry action may requeue failed items. Leave other unconfirmed
writes uncertain, including cancellation and interrupted requests. Never replay
them or issue a second chat request.
