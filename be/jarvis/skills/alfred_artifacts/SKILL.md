---
name: alfred-artifacts
description: Store and retrieve a paired device original under current owner grants.
---

Pass key=None to scripts/artifacts.py for ordinary files. Require an absolute
metadata.original_path and a positive signed 64-bit integer metadata.file_revision.
Reject transcript_id. Use the exact path string as opaque identity data within
the verified organization, owner and paired device. Never resolve or open it.
Return the stable artifact ID for each input, including repeated paths.

Publish a higher revision at that ID with its new data and metadata. Reject
different content at the current revision. Let identical retries converge
without extending expiry. An older revision cannot replace a newer one.
Retain the full identity digest in the ordering marker after retirement so
only a newer revision of the same file can republish at that ID.

For transcripts use Alfred's explicit ID and version one. Reject conflicts
with ordinary files, other devices, owners, metadata or data. Neither retries
nor expired transcripts start another publication.

Require an active paired device in this organization before, during and after
publication. Propagate uncertain writes so the caller can retry the same item.
For reads, check the current owner grant and retention through the shared
authorized read path. For transcript submission also require the exact device.
Return the same unavailable response for expired, missing and foreign IDs.
