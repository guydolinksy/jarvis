---
name: pairing
description: Pair, confirm and forget a Jarvis device from local controls.
---

Use `scripts/device.py` with HTTPS origins or HTTP loopback. Save the issued
credential in the OS vault under a random reference before committing the
pending connection. Roll back that credential on a failed settings save.
Open the browser with only the short-lived state and return the server expiry.

Confirm through the credential's status response. Recheck the local entry under
the settings lock and reject a change of device ID. Pending and denied responses
grant no access. Forgetting disables dependent schedules and relay before
removing the local credential. Server revocation remains a separate owner action.
