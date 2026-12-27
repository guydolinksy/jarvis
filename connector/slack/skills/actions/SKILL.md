---
name: actions
description: Validate Slack onboarding selections and refresh the original welcome.
---

Process each configuration's queue serially under the welcome lock. Socket acknowledgment confirms receipt only. After the host checks the fresh app credential, use `handle_click` in `scripts/run.py` to verify the app, workspace, configuration route, original bot post, exact button and private channel. Require the same human peer in the two-member roster and a fresh directory match.

Submit the callback once to BE for atomic binding, expiry and single-use checks. Only BE can accept a selection and create the private turn using the stored skill name. Do not consume a mismatched action or generate a second turn to repair the display.

Keep the original rich text. Use the remaining ordered buttons from BE and check the state version after each confirmed edit. Apply newer, smaller sets only. After an explicit HTTP 429, wait and reload state before one retry. Stop on uncertain edits. A stale button confers no authority.
