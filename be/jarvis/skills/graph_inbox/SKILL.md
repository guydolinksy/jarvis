---
name: graph-inbox
description: Synchronize one authorized delegated Outlook Inbox delta page.
---

The scraper calls scripts/sync.py once per configured source per pass. Acquire
a three-minute lease only for a due source matching tenant, client and user.
Require the organization owner profile. Pass only OAuth inputs to the exchange
and the resulting bearer to Graph. Persist rotated refresh tokens immediately
under the lease. Keep continuation links encrypted between passes.

Use immutable item IDs and source order. Translate removed items to deletes
and scope new content to the bound user. Extend the lease before publication.
Block permanent validation or authorization failures. Defer transient errors
without advancing the checkpoint. Save the continuation only after all records
are accepted or duplicates. Continue immediately for another page or wait the
configured interval after the terminal delta.
