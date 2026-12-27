---
name: teams-replies
description: Deliver claimed answers privately and settle each claim once.
---

Run `drain_replies` in `scripts/replies.py` under the current configuration.
Claim up to eight jobs per poll, locking each claim through its result.
Stop on an empty queue and refresh on a stale revision. Dispatch verification
claims to the read-only continuity workflow.

Restrict sender replies to the original two-person chat without a subthread.
Match private jobs to a published and live recipient. Only unpinned private jobs
may open a DM. Recheck routing before one plain-text send. Truncate long replies
within the single-message limit. Never post to a group.

Report definitive recipient failures separately from a missing pinned chat.
Ambiguous evidence or an uncertain write yields unknown. Attempt one result
callback even on failure. Do not replay a claim or callback.
