---
name: personal
description: Send one private API request as the authorized Mattermost owner.
---

# Mattermost personal

Accept only shared listener dispatches to `send_as_user` in
[scripts/personal.py](scripts/personal.py). Require send permission, an
exact configuration binding, a personal token and a listed channel. Use
pinned requests to check the active local human account, live channel and
membership. Never substitute a service account.

Submit once. Return a native message ID only after checking the author and
destination. Report explicit denial as forbidden and pre-submit outages as
unavailable. Treat an unconfirmed submission as uncertain and do not retry.
