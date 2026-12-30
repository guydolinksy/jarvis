---
name: alfred-reverse-mcp
description: Route an owner's MCP request through an active paired desktop to its local proxy.
---

Use [the relay workflow](scripts/workflow.py) for device registration,
route discovery and calls. Accept only a device-initiated socket after
the host authenticates the bearer. Bind the lease to the organization,
owner, device, credential digest and a fresh session. Renew an unexpired
30-second lease only on pong. Replace routes on registration and clear
only the bound session on disconnect.

Require a live owner and an explicit device and advertised prefix. Allow
only tools/list and tools/call. Generate the correlation ID server-side.
Store one encrypted outstanding request per device for up to 25 seconds.
Claim it atomically before sending. Accept only the first correlated answer
for the claimed slot while both deadlines and the session remain valid.
Check the owner again before returning the decrypted result.

Fail on a busy route, replacement, revocation, timeout or disconnect.
Clean up only the matching slot. A local operation may have run even when
no answer arrived. Do not resend or switch devices. Keep local credentials
and target addresses on the desktop.

Check credential lifetime on discovery, dispatch and result polling.
Recheck the bound credential, owner and session on idle polls, route changes,
claims, replies and heartbeats. Rotation clears the relay. An old socket
can clean up only its own credential and session.
