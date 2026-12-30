---
name: email-service-inbox
description: Receive direct, authenticated mail sent to one Jarvis service account.
---

Run `scripts/receive.py` with one service inbox lease and the job-bound IMAP password. Open INBOX read-only. On the first claim or UIDVALIDITY change, acknowledge the current UIDNEXT minus one without replay. Otherwise examine at most 20 UIDs in the next 8,192-UID range, in ascending order.

Require the exact service recipient and one sender. Check the top Authentication-Results field against the configured receiving server and require a DMARC pass for the exact From domain. Reject ambiguous identity, automated responses, mailing lists, bounces, self mail and unsafe thread headers. Do not use quoted headers, body text or Reply-To for routing. Preserve the authored body and quotations as message data.

Post one lease-bound page including skipped progress even if empty. Never advance locally. On transport or acknowledgment failure let the lease expire. Only BE can authorize a turn, deduplicate the receipt and schedule a reply.
