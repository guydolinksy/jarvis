---
name: personal
description: Send one explicit Mattermost post as the authorized owner or Jarvis.
---

# Explicit Mattermost sends

Use [scripts/personal.py](scripts/personal.py) only for private listener
dispatches. For `me`, require the owner's send grant, configured site, human
account and listed channel. For `assistant`, require backend authorization and
the active host's exact service configuration and session. Check the native
account, active channel and membership. Check both participants for a service
DM. Do not create a DM, join a channel or substitute another identity.

Read the newest uncollapsed posts directly from that channel immediately
before submitting. Include all authors, thread replies and non-text posts.
Reject any creation time newer than `at` as stale. Block the write if the
channel head or timestamps cannot be verified. Do not use polling cursors
or imported history.

Submit once. Confirm the native ID, author, destination and text. An
unconfirmed submission is uncertain. Do not retry.
