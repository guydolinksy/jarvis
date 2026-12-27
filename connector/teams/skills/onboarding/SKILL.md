---
name: teams-onboarding
description: Render an ordered welcome and bind linked actions to the Teams receipt.
---

Use `invite` in `scripts/onboarding.py` for private /onboarding requests.
Validate all entries and any parallel URL list before opening a DM.
Keep the cohort text first and one line per skill in supplied order.
Escape HTML, preserve authored HTTP and HTTPS links and place generated
confirmation links only on skill names. Reject invalid action destinations.
Use plain text when there are no links. Add no suggestions or extra URLs.

Submit once through the service workflow. For linked actions return the peer,
chat and post IDs to BE. BE owns confirmation, expiry and single use.
Do not install skills, follow action links or resend a failed rich message.
