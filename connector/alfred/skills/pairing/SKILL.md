---
name: alfred-pairing
description: Pair a desktop with the signed-in owner and authorize its subsequent requests.
---

Use [the pairing workflow](scripts/workflow.py) when a desktop requests a
connection or an owner manages devices in My Connections.

- Allow only a native request to start pairing. Issue independent random state
  and credential values. Store their digests for ten minutes. Only state
  belongs in the browser. Pending status grants no device access.
- Require the signed-in owner's same-origin confirmation. Preview without
  consuming state. On registration, write to the live session and consume
  the unexpired organization-scoped state in the same transaction. Fail if
  logout, deletion or another confirmation wins.
- List and revoke only the current owner's devices. For desktop operations,
  resolve one bearer digest in the configured organization. Require a
  confirmed device and an existing owner profile. Never take the owner
  from the submitted body. Pairing grants no personal sending permission.
- On same-origin code issuance, lock the valid session and replace only
  the current owner's pairing digest and ten-minute expiry. Cancellation
  clears that field. Redeem only from a native client. Match the normalized
  code against a live owner and consume it atomically with device creation.
- Accept a fresh desktop-generated credential for redemption or renewal.
  Store digests only. Reject reuse. Compare the previous active credential
  on rotation and clear its relay in the same write. Preserve device ID,
  ownership, creation time and grants. Keep codes and credentials out of
  errors, URLs, logs, configuration and device summaries.
- Set renewal at 60 days and expiry at 90 days for both pairing methods and
  each rotation. Existing credentials without either timestamp are due
  immediately and remain valid until rotated or revoked. Expiry denies
  desktop access without deleting the paired device or its owner grants.
