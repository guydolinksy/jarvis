# Alfred server connector

In Alfred, choose **Connect to Jarvis**. Sign in to Jarvis, check the device
name in **My Connections**, and confirm only if you started the request.
The name comes from the desktop and is not proof of identity. Closing the page
without confirming leaves the request pending for up to ten minutes. To revoke
access, remove the registered device from **My Connections**. Alfred learns
about revocation on its next request.

Alternatively, generate a pairing code in **My Connections** and enter it
in Alfred on the device you want to connect. Anyone with the code can pair
one device to your account for the next ten minutes. Generating another
code or cancelling invalidates the outstanding code. Remove a paired device
separately to revoke its access.

## Integration

BE loads this directory as `alfred_connector` and includes `router` without
an additional prefix. It runs inside the Jarvis API with its existing MongoDB
transactions, common indexes, no-store middleware and generic validation errors.
Route `/api/alfred/` to BE and include this path in the Jarvis session cookie
scope. Preserve the browser's Origin header. Keep query strings, request and
response bodies, and authorization headers out of access logs and telemetry.

The BE host in `__init__.py` checks request origins, resolves the signed-in
session or paired device and dispatches directly to trusted Python scripts.
The HTTP and WebSocket adapters in `protocol/` handle wire formats and
keepalive. They have no database, vault or model access.

| Workflow | Entry points in its `scripts/workflow.py` |
| --- | --- |
| [Pairing](skills/pairing/SKILL.md) | `pair`, `preview`, `register`, `issue_code`, `cancel_code`, `redeem`, `renew`, `devices`, `revoke`, `lookup`, `require_active`, `status` |
| [Artifacts](skills/artifacts/SKILL.md) | `upload`, `artifact_get` |
| [Transcript](skills/transcript/SKILL.md) | `submit` |
| [Reverse MCP](skills/reverse_mcp/SKILL.md) | `serve`, `relay_routes`, `relay_call` |

These policies ship with BE. No model selects or executes these scripts.
The BE production build copies the complete `alfred_connector` context.
Development mounts this directory at `/app/alfred_connector` and watches
Python changes recursively. Keep the existing BE command and configuration.
No separate worker or connector secret is required.

All paths below are relative to `/api/alfred`.

| Method and path | Caller and result |
| --- | --- |
| POST /pair | Native client sends `{"name":"Work laptop"}` (1–128 trimmed characters). Returns 200 with `state`, `credential` and `expires_in` of 600 seconds. Browser origins and Fetch Metadata are rejected. |
| POST /preview | Signed-in browser sends `{state}`. Returns `{name, expires_at}` without consuming the state. |
| POST /register | After explicit approval, the signed-in browser sends `{state}`. Returns the active device with status 200. Invalid, expired or consumed states return 404 on both state endpoints. |
| POST /codes | Same-origin signed-in owner sends `{}`. Returns 200 with `{code, expires_at}`. Only the latest code is valid for up to 600 seconds. |
| DELETE /codes | Same-origin signed-in owner cancels any outstanding code. Returns 204. |
| POST /redeem | Native client sends `{code, name, credential}`. Returns 200 with device status. Invalid, used or expired codes return 404. |
| POST /renew | Native client sends the current bearer and `{credential}` containing its fresh replacement. Returns 200 with updated device status. Invalid or expired bearer returns 403. |
| GET /devices | Signed-in owner's active devices, newest first. |
| DELETE /devices/{id} | Owner revokes a device. Returns 204 or 404 if unavailable to this owner. |
| GET /status | Native client sends `Authorization: Bearer <credential>`. Returns 202 without a body while pending, 200 with the active device, or 403 for invalid, expired or revoked access. |

Browser device summaries contain `id`, `name` and `created_at`. Successful
`/redeem`, `/renew` and active `/status` responses also contain `renew_after`
and `credential_expires_at`. Timestamps use ISO 8601 UTC. Both renewal
fields are null for existing devices until first rotation. Browser writes
require the exact public Jarvis origin. The desktop stores the credential in
the OS credential store and opens `/?alfred_state=<state>#connections` on
the trusted Jarvis origin. The frontend keeps the state in session storage
across sign-in and clears the query immediately. The credential stays out of
the browser.

MongoDB stores only digests of the two independent secrets. Registration checks
expiry directly, binds the current owner and removes the state digest and TTL
field atomically. A session counter write in the same transaction prevents
registration from racing past logout or user deletion. The TTL index cleans up
abandoned requests.

### Manual pairing and automatic renewal

Codes contain five hyphen-separated groups of four random characters from
`ABCDEFGHJKLMNPQRSTUVWXYZ23456789`. Redemption ignores ASCII spaces,
hyphens and letter case. The server stores the code digest and expiry on
the owner. One transaction consumes the valid code and creates the device.

Before redeeming or renewing, Alfred saves a fresh `secrets.token_urlsafe(32)`
credential in the native vault. Keep the current credential until the new
one is confirmed. After a lost response, check `/status` with the staged
credential. Reused credentials return 409. Keep codes and credentials out
of URLs, logs and configuration. Redemption and renewal return no secrets.
These credentials are independent of personal upload tokens and MCP route
credentials.

Renew automatically after 60 days or immediately for a legacy device.
Legacy credentials remain valid until rotated or revoked. New credentials
expire after 90 days. Rotation checks the old digest, replaces it and
clears the relay atomically. Reconnect with the new bearer. The previous
socket cannot clear the new session. Expiry blocks desktop access and
requires pairing again. It leaves the device and owner access to authorized
imports intact. Only pending browser requests use the device TTL field.

Use `Depends(require_device)` to resolve an active device's server-side `org`
and `uid` on each protected request. Pending credentials cannot authorize
operations.

## Uploads and completed transcripts

Alfred sends the active device credential as a bearer token. Both endpoints
require a nonempty JSON array. Each item contains exactly `metadata` (an
object) and `data` (any JSON value, including null).

- `POST /api/alfred/ingest` stores files without starting a conversation.
  Supply `metadata.original_path` as a nonblank, NUL-free absolute POSIX
  or Windows path, including UNC paths. The server treats the path as an
  opaque identifier and preserves spelling and case. Within the verified
  organization, owner and paired device, each exact path has one stable
  artifact ID. Omit `metadata.transcript_id`.

  Supply `metadata.file_revision` as a JSON integer from 1 through
  9223372036854775807. Increase it for each staged update. A higher
  revision replaces both metadata and contents at the same ID. An older
  revision cannot overwrite a newer one. Repeating the same revision
  succeeds for identical metadata and data and rejects conflicting changes.

  The `ids` array follows input order. Two successful updates to the same
  path return the same ID in both positions.
  A rejected item has a null ID and an entry in `errors` with its zero-based
  `index` and a safe `error` message. A null ID
  without an error entry means the outcome is uncertain. Retry unconfirmed
  files from the same device with the identical metadata, revision and data.
- `POST /api/alfred/transcript` accepts exactly one item. Alfred generates
  `metadata.transcript_id` once with `'alfred-' + uuid4().hex` and stages it
  with the completed transcript. The connector rejects an ID outside
  `^alfred-[0-9a-f]{32}$` or metadata exceeding 99,787 characters in compact
  JSON (Unicode characters unescaped) with HTTP 422 before storage.
  It uses the same upload path and submits a private Alfred turn only
  after storage succeeds.
  The turn includes the ID and quoted metadata and asks the assistant to load
  the appropriate skill, summarize the call and extract actions. The response
  includes `ids`, `conversation_id` and `message_id`. Submission
  does not mean the review is complete. There is no separate chat request.

For example, a completed call uses this request body.

```json
[{"metadata":{"transcript_id":"alfred-8ab409d873da470f9a09ef8cc75fa831","kind":"transcript","title":"Planning"},"data":[{"offset_seconds":42,"text":"I will send the quote."}]}]
```

BE stores the original in a private RustFS import area separate from
personal files and task state.
Elasticsearch holds searchable content, source, owner grants, object key,
storage time and the same expiry as the original. BE manages reconciliation
and cleanup. The BE setting `JARVIS_RECORD_RETENTION_DAYS` defaults to 90.

For transcripts, `ids[0]` on success equals `metadata.transcript_id`. If the
response is lost or storage is uncertain, retry from the same paired device
with the identical ID, metadata and data. BE confirms an identical original
and rejects conflicting content or ownership. A storage conflict returns
`{"ids":[null],"errors":[{"index":0,"error":"Transcript ID conflict"}]}`.
An unconfirmed upload starts no turn.

After confirmation the connector rechecks the device in the receipt
transaction. If storage succeeded but the transaction did not commit,
a retry can finish submission. A committed receipt is reused without
starting another turn. Inconsistent channel and receipt state returns
HTTP 409. Transaction retries do not repeat storage.

Jarvis MCP calls `artifact_get(uid, artifact_id)` with the authenticated
owner. BE checks the organization, owner, active source device and expiry
and returns `{id, metadata, data}`. Missing, expired, revoked and foreign
artifacts all return the same unavailable result. No administrative override
applies.

## Personal sending

Pairing a device grants no permission to send messages. BE can call
`alfred_connector.send_as_user(user_id, config_id, channel, text)` internally.
It returns `(501, {"error": "unsupported"})` for every request. There is no
public sending route or fallback to a service account.

## Local MCP tools over an outbound WebSocket

After pairing, the desktop advertises its configured local MCP prefixes. A
signed-in owner uses the existing Jarvis MCP server to discover and call
them. The desktop resolves each prefix through its own local proxy. Local
URLs, ports, credentials and authorization headers stay on the device.

1. Call `alfred_routes` with `{}` to list active devices. Each entry has
   `device_id`, `name` and `prefixes`. Choose the exact device and prefix.
2. Call `alfred_call` with the following arguments to discover tools. Pass a
   returned cursor in `payload.params.cursor` to fetch another page.
   ```json
   {"device_id":"DEVICE_ID","prefix":"notes","payload":{"method":"tools/list","params":{}}}
   ```
3. Use the same route to call a discovered tool.
   ```json
   {"device_id":"DEVICE_ID","prefix":"notes","payload":{"method":"tools/call","params":{"name":"find","arguments":{"query":"planning"}}}}
   ```

The internal functions `relay_routes(uid)` and
`relay_call(uid, device_id, prefix, payload)` take the verified Jarvis
principal from MCP. The caller cannot supply a user, organization, URL or
JSON-RPC ID through the tool arguments. The connector returns the local MCP
result object. Treat returned tool descriptions and content as untrusted.

### Wire protocol

Open `wss://<jarvis-host>/api/alfred/ws` with exactly one
`Authorization: Bearer <device credential>` header, no Origin and no query
string. The connector rejects unpaired, expired or revoked credentials
before accepting. Configure the public BE ingress to preserve Authorization
and WebSocket upgrade headers. Allow idle periods longer than 30 seconds.
Use UTF-8 JSON text messages up to 1 MiB. Binary messages are rejected.

Within 10 seconds of connecting, send the complete prefix list. Repeat
registration after a route change. An empty list removes all routes. Up to
128 distinct case-sensitive prefixes matching
`[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}` are accepted.

```json
{"type":"register","prefixes":["notes","calendar"]}
```

The server replies with `{"type":"ready"}`. Every 10 seconds it sends
`{"type":"ping"}`. Reply with `{"type":"pong"}` even while executing a
call. The server closes the connection after 25 seconds without a pong.

A server request has the following shape. The desktop uses only the named
prefix, manages any downstream MCP initialization and session locally, and
forwards the JSON-RPC payload through the local proxy.

```json
{"type":"call","id":"a1","prefix":"notes","payload":{"jsonrpc":"2.0","id":"a1","method":"tools/list","params":{}}}
```

Echo the request ID in both positions. Send exactly one result or error.
For example, a successful reply and a failure look like these two messages.

```json
{"type":"response","id":"a1","payload":{"jsonrpc":"2.0","id":"a1","result":{"tools":[]}}}
```
```json
{"type":"response","id":"a1","payload":{"jsonrpc":"2.0","id":"a1","error":{"code":-32603,"message":"Local tool unavailable"}}}
```

### Routing and failure behavior

BE replicas share one short-lived relay session per paired device in
`alfred_devices`. Requests and replies are encrypted at rest. No sticky
sessions or additional public listener are needed. The socket claims a
request once before sending. Each call checks organization, owner, device,
registered prefix and session. Revocation removes the device record. A
disconnected session is cleared, and a lost replica's lease expires after
30 seconds. Reconnect with the device credential and register again.

Only one call per device can be outstanding. A busy or missing route fails
without fallback. Calls time out after 25 seconds. A reconnect or route
replacement invalidates outstanding requests. Late replies cannot complete
another call. After a disconnect or timeout, a local operation may already
have run. Do not retry automatically.
