---
name: alfred-artifacts
description: Import ordered batches from a paired desktop and retrieve a private original by ID.
---

Use [the artifact workflow](scripts/workflow.py) for both ingest and the
storage step of transcript review. Ingest alone starts no conversation.

1. Use the authenticated device and a nonempty list of metadata and data
   pairs. Assign one fresh Alfred ID per item. Call BE imports once per
   item in input order. Never infer ownership from metadata.
2. Return each confirmed ID at its input position. Leave a null ID on
   rejection (409 or 422) with a safe indexed error. Leave a null ID without
   an error on uncertainty (503). Propagate other failures. Do not resubmit
   uncertain writes or advance a desktop checkpoint on their behalf.
3. For retrieval, require the verified MCP owner and a valid Alfred ID.
   Delegate current organization, device grant and expiry checks to BE
   imports. Do not expose object keys or distinguish foreign originals from
   unavailable ones.
