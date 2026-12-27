---
name: jabber-onboarding
description: Render the cohort text and offered skills for the intended Cisco account.
---

# Deliver a private welcome

[Workflow implementation](scripts/run.py)

Use `onboarding` for a validated backend invitation. Keep cohort text first and preserve skill order. Reject empty content, invalid action URLs and mismatched URL counts. Keep authored links in both representations. Use generated confirmation links only on rich skill names. Plain text contains no generated action URL.

Pass one welcome to the service message workflow with the email, instance and service account. Return the submission outcome and any action correlation fields unchanged. Do not provision a Cisco account or perform an action on behalf of the recipient.
