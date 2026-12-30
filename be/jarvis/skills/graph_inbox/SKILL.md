---
name: graph-inbox
description: Synchronize a delegated Microsoft Graph Inbox and submit authorized mail.
---

Run scripts/sync.py under one mailbox lease. Read the encrypted app and grant
for this organization and configuration. Recheck the Microsoft account and
mailbox after every refresh. Persist rotated refresh tokens immediately.
Check the current personal owner before import. Keep service originals in
their isolated service scope with the same storage expiry as personal imports.

Read Inbox deltas with immutable IDs. Include the subject and available body
and flag preview fallback and truncation. Apply removals. Commit the encrypted
provider continuation only after every record is accepted or duplicated.
Require sync_interval_seconds on the selected service. Wait that interval after the terminal delta. On a lost delta token, retire the
old generation and rebuild from Inbox. Block permanent permission errors.

Use scripts/delivery.py for one delegated send. Service contacts require a
current verified destination. Personal sends require the exact owner's
separate Allow send permission. Recheck the lease, account and permission
before submission. Do not repeat an uncertain send.

Use scripts/service.py only for service Inbox turns and explicit freshness
checks. Persist the first observation time before the initial service delta.
Require Exchange Online receiving evidence, composite authentication and
exact-domain DMARC pass, one verified sender and one direct service recipient.
Use the shared private email receipt path. Recheck the immutable source,
mailbox and recipient before replying through Graph. Skip unsupported or
ambiguous mail. Personal deltas never initiate turns.

For send_message recheck both Inbox and Sent Items across all peer threads
and pages before submission. Refuse incomplete or unstable reads, timestamps
with ambiguous ordering and any newer message. No sender fallback.
