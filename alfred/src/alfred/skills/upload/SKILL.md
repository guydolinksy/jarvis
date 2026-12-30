---
name: upload
description: Deliver staged artifacts and completed transcripts to the paired site.
---

Core resolves the enabled destination and fetches its OS credential before
`scripts/batch.py` claims any items. Drain ordinary items first, then transcripts.
Use queue order within each kind. Send at most 32 ordinary items to ingest
or one transcript to transcript. Always send an array of metadata and data pairs.

Accept a matching count of positional IDs with nonempty confirmed strings.
Revisions of one exact path share an ID. Distinct paths have distinct IDs.
Release only the confirmed revision's body. Mark explicit item rejections,
HTTP 400, 401, 403, 413, 422 and connection establishment failures as failed.
For a transcript require metadata.transcript_id matching `^alfred-[0-9a-f]{32}$`
before sending. Confirm only when ids[0] equals that ID. Keep mismatches,
cancellations and interrupted requests unconfirmed. Only the owner's retry
action for this pairing may requeue failed or unconfirmed uploads with a valid
stored transcript ID or original path and file revision. Resend the unchanged
body. Never retry automatically or issue a second chat request.
