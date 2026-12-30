---
name: alfred-artifacts
description: Import ordered batches from a paired desktop and retrieve a private original by ID.
---

Use [the artifact workflow](scripts/workflow.py) for both ingest and the
storage step of transcript review. Ingest alone starts no conversation.

1. Use the authenticated device and a nonempty list of metadata and data
   pairs. For ingest pass a null key to BE. BE validates the absolute
   `metadata.original_path`, positive signed 64-bit integer
   `metadata.file_revision` and absence of `metadata.transcript_id`.
   Preserve the exact path as opaque data. BE derives the ID from the
   verified organization, owner, paired device and path. A higher
   revision replaces the original at that ID. An older revision cannot
   overwrite it. Reusing a revision requires identical metadata and data.
   For transcript review use only the validated single item's
   `metadata.transcript_id` as the key. Pass metadata and data unchanged.
   BE checks the key against the device, owner and original and confirms
   identical retries or rejects conflicts. Call BE imports once per
   item in input order. Never infer ownership from metadata.
2. Return each confirmed ID at its input position, including repeated
   file IDs. Reject malformed file IDs returned by BE. Leave a null ID on
   rejection (409 or 422) with a safe indexed error. Leave a null ID without
   an error on uncertainty (503). Propagate other failures. The desktop
   may retry an unconfirmed file with the unchanged revision and payload.
   Leave retries and checkpoint advancement to the desktop.
3. For retrieval, require the verified MCP owner and a valid Alfred ID.
   Delegate current organization, device grant and expiry checks to BE
   imports. Do not expose object keys or distinguish foreign originals from
   unavailable ones.
