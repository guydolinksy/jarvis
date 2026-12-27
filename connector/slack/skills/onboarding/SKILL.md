---
name: onboarding
description: Deliver one approved Slack welcome or explicit administrator DM.
---

Run `scripts/run.py` (`onboarding`) under the configuration's welcome lock. Claim one job at the current revision. Validate the authored message and ordered skill buttons before opening a DM. Require one matched human recipient and consistency with any explicit native ID.

Confirm the exact channel and peer with BE before posting. Send once, preserving literal prose, supported links and button order. Bind callback values only to a confirmed Slack channel and timestamp. Report success for email-addressed invitations after successful submission and any required binding.

Report definite preparation failures and explicit rejections. Leave uncertain submissions, timeouts and lost confirmations unresolved. Do not resend, substitute a recipient or infer failure from elapsed time.
