---
name: alfred-records
description: Accept standalone Jabber and Outlook collector records under upload grants.
---

Use scripts/records.py only through the standalone upload route. Resolve the
hashed bearer within this organization and require the matching platform and
live owner grant. For Outlook also verify the configured mailbox against the
directory address. Reject an invalid or revoked token before publication.

Bind publication and deduplication to source, owner, grant epoch and record ID.
Recheck authorization during publication and before acknowledgment. Count
duplicates separately. This route does not schedule a collector or authorize
paired-device operations.
