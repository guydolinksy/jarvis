---
name: email-personal-send
description: Submit one explicit message as the authorized owner or Jarvis mailbox.
---

Invoke `scripts/submit.py` only through the private listener after the common resolver verifies the grant, including owner, configuration, recipient, sender mode and timestamp. Require personal Allow send for me. Use the selected service grant for assistant. Keep passwords separate and never switch identities.

Authenticate once and require acceptance of the exact envelope recipient. Immediately before SMTP DATA, run `scripts/freshness.py` with the same account's IMAP grant. Examine INBOX and the unique Sent mailbox across threads, including both directions. Any newer delivery blocks submission. Refuse an incomplete scan, unresolved identity, shared timestamp second or changed snapshot.

Only a final 250 acknowledges DATA. Never retry an uncertain submission. Automatic relays and service delivery jobs have separate authorization and do not use this workflow.
