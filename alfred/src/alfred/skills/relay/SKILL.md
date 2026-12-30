---
name: relay
description: Route the selected device's reverse MCP calls to local tools.
---

Use `scripts/route.py` for one authenticated outbound session. Advertise only
configured prefixes. Require readiness before handling calls and allow one
outstanding call while the transport handles heartbeats. End the session on
overlap or an unknown frame type.

Match the exact prefix and JSON-RPC ID. Forward only tools/list or tools/call
with object parameters through the local proxy. Keep device credentials and
local destinations out of RPC payloads. Return a generic error on local failure.
Cancel outstanding work on disconnect. Core reconnects with bounded backoff
and fresh credentials, without replaying calls.

Resolve the selected prefix's optional bearer credential through Core on
each invocation. Bind its vault lookup to the confirmed pairing and exact
destination. Fail closed if a configured value is missing or unavailable.
Apply the header only to that local HTTP session, including initialization,
notifications and session deletion. Reject redirects and direct credential
echoes. Keep tokenless routes independent. Restart the relay on reference
changes. Retire replaced or deleted credentials after the settings swap.
