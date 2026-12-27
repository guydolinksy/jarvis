---
name: inbound
description: Discover active channels and submit verified inbound posts in order.
---

# Mattermost inbound

Run `refresh_groups` independently of `receive` in
[scripts/inbound.py](scripts/inbound.py). Serialize discovery per account.
Withdraw missing groups. Publish a complete, local audience and the channel
opt-in flag before delivery. For a DM require one verified peer.

Respect both service and channel start times. Walk stable pages oldest first
and skip acknowledged IDs at the cursor timestamp. Exclude service echoes,
webhooks, system posts, deletions and blank text. Recheck the sender and
full membership before each submission. Stop on changed membership.

Accept only accepted or duplicate receipts. Send a walk-in error only for
a newly accepted DM after another peer and audience check. Advance the
cursor conditionally against its previous value. On an interrupted scan,
resume from backend progress and let receipt deduplication suppress repeats.
