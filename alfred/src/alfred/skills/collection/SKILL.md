---
name: collection
description: Stage a collector page and checkpoint for one confirmed pairing.
---

Use `scripts/collector.py` to lock the component directory before recovery.
Mark interrupted sends uncertain. Core serializes actions and pulls per collector
and checks its enabled schedule after taking the lock. Give a pull only its
pairing-scoped checkpoint and staging interface.

Commit the new checkpoint together with all page items. Roll back
the page on failure. Retain pending data when the pairing is forgotten.
Keep source-specific cursors and recovery inside the collector.

For files preserve metadata.original_path exactly. Use the source only when
the field is absent and the source itself is an absolute path. Reject relative
paths, NULs and caller-supplied file_revision. Ignore unchanged restaging for
the same pairing, source and path. Give changed metadata or data a new row
and a strictly increasing positive signed 64-bit file_revision. Serialize
allocation with staging and retain the high water mark after confirmation.

Reserve metadata.transcript_id for Alfred. Reject collector-supplied IDs.
On first staging of a completed transcript, add `alfred-` followed by the
32 lowercase hex digits of a UUID4 to the metadata in the SQLite body.
Keep the original body and ID on duplicate staging and every retry.
