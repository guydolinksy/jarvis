---
name: teams-directory
description: Verify the signed-in account and publish unambiguous Teams bindings.
---

Run `scripts/directory.py` through the account worker before accepting traffic.
Match the normalized configured username to the authenticated MRI in both
directions. Reject a different region, duplicate directory keys or a changed
account or directory during publication. Use the revision BE returns.

Accept only complete, same-tenant rosters with distinct organizational members
including the service account. A filtered row cannot establish that a DM is
missing. Require exactly two people in a DM. Only use `direct` when the calling
workflow authorizes creation. Recheck session, worker, directory and revision
before committing a delivery or reporting continuity.
