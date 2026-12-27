---
name: personal
description: Send one private API request under the authorized Slack user's identity.
---

Use `scripts/run.py` (`send_as_user`) only through the personal listener after current owner, configuration, channel, grant expiry and send permission checks. Require a personal session pinned to the expected workspace and member. Reject bot identities and channels outside the grant.

Check the active unshared conversation and current membership. When DM metadata omits membership, verify the roster. Submit escaped plain text once. Return the channel-prefixed timestamp only for a receipt matching the channel and human author.

Return forbidden for denied access, unavailable for preflight outages or explicit rate limiting, and uncertain for an ambiguous write or receipt. Avoid retries and service identity fallback.
