---
name: onboarding
description: Send a single authorized welcome with ordered Mattermost buttons.
---

# Mattermost onboarding

Run `onboard` in [scripts/onboarding.py](scripts/onboarding.py) on the
dedicated invitation loop. Claim under the current revision. Resolve the
verified DM through the directory workflow, including its one forced
refresh. Keep the cohort text and offered skills in order. Generate an
independent random capability per button. Do not create an invitee account.

Require backend grant confirmation for the original claim, including any
refreshed revision, before posting. Report definite pre-send failures and
explicit rejections. Leave ambiguous writes initiated and never resend
them. Confirm the native post ID, author, DM, message and active state,
then persist action digests and report success. Retiring workers may finish
reporting their own claim.
