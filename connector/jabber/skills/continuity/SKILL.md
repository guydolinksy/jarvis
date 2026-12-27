---
name: jabber-continuity
description: Check an existing peer and message without changing chat or archive state.
---

# Verify private chat continuity

[Workflow implementation](scripts/run.py)

Use `verify_dm` for a claimed verification and `existing_dm` for a pinned private route. Require an exact directory and account match. Read the most recent stable archive page scoped to that peer. Validate origin, unique result IDs and the final cursor. Match an inbound message and any supplied digest, including a client ID used before archival.

Do not send a probe, create a chat, ingest evidence or move the cursor. Require current settings before reporting verification. A confirmed empty directory result can mean unreachable. Missing archive evidence, mismatches and uncertainty mean unknown. Never substitute a different peer.
