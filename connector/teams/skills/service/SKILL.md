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
