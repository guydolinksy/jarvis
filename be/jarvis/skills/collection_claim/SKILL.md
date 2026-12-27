---
name: collection-claim
description: Lease one authorized personal import and control its recovery.
---

Run scripts/jobs.py only for a deployed worker platform. Claim the oldest due
queued or abandoned job under a random lease and store only its digest. Check
the current owner grant and site or mailbox before releasing a job. Fail a stale
binding without returning credentials. Include only the IMAP password or scoped
user token in the encrypted job grant. Keep SMTP overrides and token management
IDs private.

Require the active lease, unexpired deadline and current binding for every
heartbeat, finish and page. Renew for five minutes. On continuous success,
schedule a new job in five minutes. Requeue retryable failures with bounded
backoff for fewer than ten attempts. Other failures stop the job. Never apply
this recovery policy to outgoing messages.
