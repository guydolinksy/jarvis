---
name: onboarding
description: Turn a verified Telegram onboarding request into ordered private welcome posts.
---

Use `scripts/workflow.py` for the private onboarding endpoint. Accept the cohort text, ordered skill names and messages, and a distinct opaque action for every skill. Validate the complete request and every batch before sending. Leave skill selection, installation and action issuance to Jarvis.

Keep the cohort text first and show it once. Preserve the supplied order and render supported web links as text entities. Do not append connections or generated links. With no skills, send the welcome alone. Otherwise group at most 100 buttons per post and pair each with its own skill.

Submit all sections through the delivery workflow under one lock. Keep each keyboard with the last text chunk of its batch. Stop at the first unsuccessful section. A later failure leaves the whole submission unconfirmed.
