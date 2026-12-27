---
name: replies
description: Verify DM continuity and deliver claimed replies privately.
---

# Mattermost replies

Use `send_reply` in [scripts/replies.py](scripts/replies.py). A successful
claim consumes the job. A verification claim permits reads only. Match the
peer by email and ID, the existing DM and its two members, and any supplied
source post. Never open a DM to establish continuity.

For a direct reply confirm the original sender or verified action marker,
post and root thread. For private results use the pinned DM when supplied.
Only an unpinned route may open a verified DM. Do not post group results to
a group. Confirm the response against the formatted text, author and route.

Report a missing chat separately from an unreachable recipient. Require
definitive native evidence. Missing source posts, ambiguous responses and
transport failures remain unknown. Report the result even during retirement
and do not repeat a write.
