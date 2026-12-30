---
name: inbound
description: Discover accessible Slack chats and deliver verified messages in order.
---

Run `direct_messages` and `groups` in `scripts/run.py` independently. Discover each DM with its eligible peer and verified address. Discover joined, unshared groups with a complete current roster and the configured opt-in flag. Remove absent groups only after a complete membership pass.

Use the configuration's `poll_interval_seconds` for DM and group history passes (integer from 1 to 120 seconds). Reject a missing or invalid interval on either a configuration read or an identity publication. Keep membership refresh, directory authorization and delivery on their own schedules. Interval edits preserve read positions.

Use the latest applicable service, channel and peer cutoff. Exclude messages through the prior cursor. Scan older thread roots for new replies, ignore bots and service echoes, and deduplicate by timestamp within the channel. Deliver in ascending order with channel-prefixed message IDs and original UTC times. Before each group event, refresh membership and stop that channel if it changed.

Let BE handle enrollment and dispatch. Only an accepted DM from the verified peer can trigger a single walk-in error post. Do not repeat it on duplicate acknowledgment or uncertain delivery. Advance the conditional cursor after acceptance or duplicate acknowledgment only. Isolate channel failures.
