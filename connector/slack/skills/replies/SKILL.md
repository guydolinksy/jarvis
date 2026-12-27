---
name: replies
description: Verify Slack DM continuity and deliver private service replies.
---

Use `scripts/run.py` (`replies`) for up to ten consumed claims per pass. End the pass on an empty queue or revision conflict. Isolate each result so a failed claim cannot block later recipients.

For direct replies, require the original DM, eligible sender, channel-prefixed timestamp and valid optional thread root. Confirm the peer before posting. For private results, resolve the exact matched recipient. Verify any pinned channel and both members, or open a DM only for an unpinned send. Keep results out of groups.

For verification, read an existing DM only. If no channel is supplied, require one matching listed DM. Check the peer, roster and any supplied source message exactly. Return the resolved ID for a successful unpinned lookup. Do not post, open a channel or advance a cursor.

Report success, definitive unreachability or unknown. Distinguish a missing pinned chat from a missing source message. Never replay a claimed write or choose fallback routes locally.
