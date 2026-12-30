---
name: pairing
description: Pair, confirm and forget a device from local controls.
---

Use `scripts/device.py` with HTTPS origins or HTTP loopback. Save the issued
credential in the OS vault under a random reference before committing the
pending connection. Roll back that credential on a failed settings save.
Open the browser with only the short-lived state and return the server expiry.

For manual pairing normalize the one-time code in memory and submit it once
in the native redeem body. Before redeem or renew, generate a fresh 32-byte
URL-safe credential, verify its vault entry and persist the pending reference.
Keep the old credential until a matching device summary confirms the change.
After an uncertain write or restart, query status with the candidate first.
Retry renewal only with the same candidate after validating the existing
credential. Never replay redemption or store the code.

Check deadlines while idle. A legacy device with two null dates is due now.
Serialize status, renewal, forgetting and uploads per pairing. Suspend the relay
and uploads during rotation. Retain the pairing key across credential changes,
restart the relay and retire old vault entries after the settings swap.

Confirm through the credential's status response. Recheck the local entry under
the settings lock and reject a change of device ID. Pending and denied responses
grant no access. Forgetting disables dependent schedules and relay before
removing the local credential. Server revocation remains a separate owner action.
