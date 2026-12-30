---
name: teams-service
description: Send one authorized message through a selected Teams service account.
---

Handle private /message requests with `message` in `scripts/service.py`.
Use `submit` for both ordinary sends and validated invitations. Keep the
worker selected at ingress and serialize writes with that worker's lock.
Reject empty content, self-delivery and ambiguous targets. A thread value
does not select a destination.

Refresh the directory and verify both directions of the target binding.
Invitations also require the expected instance, account and published peer.
Resolve or open a single DM, then recheck its members and current settings.
Return the native receipt on success. Treat any exception during submission
as unconfirmed and do not retry. Personal sends cannot use this path.

For explicit assistant sends on private port 8091 use `send_assistant` in
`scripts/assistant.py`. Use the existing worker session under its send lock.
Verify the service and owner against the directory and the exact existing
chat roster. Require a known group or the owner's DM. Do not create a chat,
redirect to another route or sign in on demand.

Read the exact chat thread from just before `at`. Inspect every page without
sender, content or inbound cursor filters. Compare original arrival times
regardless of order. After pagination, check the head again. Reject newer
messages as stale and withhold the send if coverage or identity is uncertain.
Post once and require a native receipt. Keep this check separate from
automatic replies, contact and invitations.
