---
name: collection
description: Collect authorized personal Slack history under a renewable worker lease.
---

Use `scripts/run.py` (`mine`) with the host's job-scoped session and lease-bound update callback. Verify the workspace and personal member before reading. Resume only when the job, owner, workspace, member and ordered channel list match the checkpoint digest.

Read history and threaded replies in pages of 15. Skip repeated thread roots, retain text and explicit tombstones, and key records by workspace, channel and timestamp. A missing message alone cannot signal deletion. If a Slack cursor expires, replay the affected history or thread. Reject incomplete pagination.

Send even empty pages with the proposed checkpoint and deterministic page ID. Advance only after acknowledgment. The host renews the lease during rate limits and stops work on lease loss without finalizing. Leave recovery to the backend on interrupted renewal.
