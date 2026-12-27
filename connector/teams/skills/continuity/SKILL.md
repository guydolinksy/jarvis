---
name: teams-continuity
description: Verify an existing direct conversation on a backend verification claim.
---

Invoke `verify_dm` in `scripts/continuity.py` only on a claim. Saving settings
does not trigger verification. Do not create chats, post, forward history or
advance a cursor. Require live and published email agreement, the correct
service account and peer, and the original chat if pinned. Check any supplied
message ID and its author. Recheck the roster and routing revision.

Only a complete roster can establish absence. Treat conflicting or incomplete
evidence as unknown. Return a discovered channel ID only for a successful
unpinned verification so BE can compare the original binding.
