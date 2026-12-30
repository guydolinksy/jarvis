---
name: collection
description: Collect authorized personal Slack history under a renewable worker lease.
---

Use `scripts/run.py` (`mine`) with the host's job-scoped session and lease-bound update callback. Verify the workspace and personal member before reading. Require an explicit `config_id`. Bind progress to the owner, selected configuration, workspace, member and ordered channel list. Resume pagination and the fixed cutoff only for the same job. For a fresh job, start at the first channel and reuse only the last fully acknowledged cutoff. The backend schedules the next pass after success using the selected configuration's required `sync_interval_seconds` (1–86400).

Read history and threaded replies in pages of 15, including older threads. Skip repeated thread roots. Submit text created or edited after the previous cutoff through the current cutoff, plus explicit tombstones regardless of original timestamp. Key records by workspace, channel and timestamp. A missing message alone cannot signal deletion. If a Slack cursor expires, replay the affected history or thread. Reject incomplete pagination.

Send even empty pages with the proposed checkpoint and deterministic page ID. Advance only after acknowledgment. The host renews the lease during rate limits and stops work on lease loss without finalizing. Leave recovery to the backend on interrupted renewal.
