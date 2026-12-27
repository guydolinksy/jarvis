---
name: collection
description: Collect authorized personal channel changes under a backend lease.
---

# Mattermost collection

Run `mine` in [scripts/collection.py](scripts/collection.py) with the
host-provided job session and lease update function. Verify the active
personal account and explicit channel scope. Check membership on every page.
Use the owner, configuration, site, account and sorted channel set to scope
progress. Resume pagination only within the same job.

Renew the lease during long scans. Read changes since each completed position
and fall back to paged history for a capped response. Preserve the first
page high-water mark. Send edits and deletions with provenance, a stable
page ID and the next checkpoint, including empty pages. Wait for each
acknowledgment. Stop on a lease conflict. Resume retryable failures from
backend-accepted progress.
