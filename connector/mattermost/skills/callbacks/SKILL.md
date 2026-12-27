---
name: callbacks
description: Validate and consume a single Mattermost onboarding action.
---

# Mattermost callbacks

Use `Actions.save` and `Actions.click` in
[scripts/callbacks.py](scripts/callbacks.py). Store a digest with the
organization, configuration, account, instance, recipient, owner, email,
DM, post, offered name and creation time. Expire each action after 24 hours.

Match the callback context and native IDs. Recheck the active configuration,
recipient, original service post and two-person DM before consuming anything.
Atomically remove only the matching unexpired record with a fresh clock and
the full binding. A rejected callback leaves valid actions available.

Post the stored name once with the service marker. Submit `Onboard skill <name>`
as a private inbound turn using the confirmed post ID and time. Do not
install skills, trust a caller-supplied name or replay a consumed action.
