---
name: jabber-service-message
description: Send a single authorized service stanza through the selected worker.
---

# Submit a service message

[Workflow implementation](scripts/run.py)

Use `submit` for private backend message requests and verified onboarding. Serialize submissions under the selected worker lock. Validate text, thread, current revision, active transport and bound sender. Reject rooms and self. For onboarding also require the supplied account and instance, refresh changed directory bindings and verify the exact email before sending.

Include the stanza ID and private route when an onboarding action needs correlation. Return failure before submission, success for a queued stanza and unconfirmed for an uncertain write. Do not retry, switch accounts or accept personal credentials.
