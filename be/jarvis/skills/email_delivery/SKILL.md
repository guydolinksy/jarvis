---
name: email-delivery
description: Grant one queued service email and correlate the explicit delivery result.
---

Use scripts/outbox.py for the private email worker. Atomically take the oldest
queued job for a current service account. Validate the invitation or private
contact and reject delivery to the service mailbox itself. Issue onboarding
actions only for invitations. Publish only the job-bound SMTP password in the
encrypted grant and return its reference with the authorized destination.

Require the job, lease and existing configuration before recording a result.
Leave a granted job alone when no result arrives. Elapsed time or expired
credential access cannot establish failure or justify another send.
