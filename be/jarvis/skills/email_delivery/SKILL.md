---
name: email-delivery
description: Grant one queued service email and correlate the explicit delivery result.
---

Use scripts/outbox.py for the private email worker. Atomically take the oldest
queued job for a current service account. Validate the invitation or private
contact and reject delivery to the service mailbox itself. For MCP owner
contact, recheck the encrypted owner binding, credential digest, enrollment
and verified recipient before granting delivery. Keep this proof in BE.
Issue onboarding actions only for invitations. Publish only the job-bound SMTP password in the
encrypted grant and return its reference with the authorized destination.

Require the job, lease and existing configuration before recording a result.
Leave a granted job alone when no result arrives. Elapsed time or expired
credential access cannot establish failure or justify another send.

Use scripts/inbox.py for the service IMAP lease and accept one ordered page
of up to 20 messages. The connector verifies the exact recipient and the
configured top Authentication-Results header. Require empty baselines on
first contact and changed UIDVALIDITY. Store progress and receipts together.
Keep the service checkpoint independent of personal imports and user deletion.

Accept only current enrolled mailbox owners. Scope private threads to the
configuration, mailbox and verified owner. Deduplicate by configuration and
Message-ID. Recheck the route before generation and completion. Commit the
receipt and its encrypted reply together. Return a stable Message-ID for
each SMTP job and preserve the triggering message or invitation in the reply
headers. Never derive recipients from reply headers or generated text.
