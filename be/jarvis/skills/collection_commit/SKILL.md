---
name: collection-commit
description: Publish a leased import page and atomically accept its checkpoint.
---

Run scripts/pages.py with the validated page from the private worker route.
Require an active lease before accepting a replay. Compare the whole page
except its lease with the receipt for this grant, job and page ID. An identical
replay succeeds without publishing again. Reject conflicting content and
inconsistent operations.

Bind each write to the owner, source configuration and grant epoch. Keep input
order and check lease, configuration and starting checkpoint throughout.
After every write succeeds, recheck inside the receipt transaction. Commit the
page fingerprint, count, encrypted checkpoint and lease extension together.
On interrupted publication leave the prior checkpoint in force.
