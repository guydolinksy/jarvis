---
name: jabber-directory
description: Publish a scoped snapshot and verify unknown direct senders.
---

# Verify service directory bindings

[Workflow implementation](scripts/run.py)

Call `publish` after binding the account, on refresh and when a welcome needs a changed directory. Serialize publication per worker. Use encrypted XEP-0055 lookups in batches of eight. Accept a single exact normalized email and a unique bare user JID within the account domain. Exclude the service, room domains, duplicate users and conflicting bindings.

Publish the revision, instance, account and verified pairs. Commit bindings only after the response still matches this directory and transport. For walk-ins, `discover` requires nickname and email searches to agree. A rejected known email cannot bypass snapshot checks. Only an explicit empty result supports a missing-recipient decision.
