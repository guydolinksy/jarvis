# Jarvis MCP gateway

Build with `docker build -t jarvis-mcp:local ./mcp` from the repository root.
Keep port 8000 private. `GET /health` reports process liveness.
`POST /api/mcp` serves stateless MCP requests from LibreChat.

| Environment | Value |
| --- | --- |
| MONGO_URL | MongoDB URI with read access to Jarvis `mcp_credentials`, `users`, `channel_inbox`, `dm_channels`, `channel_routes` and `private_schedules` |
| LIBRECHAT_MONGO_URL | MongoDB URI including the native database name, with read access to `users`, `schedules` and `scheduleruns` |
| LIBRECHAT_REDIS_URL | Authenticated LibreChat Redis URL. Grant only `HMGET` on `::stream:{*}:job` for the default prefix. |
| LIBRECHAT_REDIS_PREFIX | Raw LibreChat Redis key prefix, empty by default. For prefix `site`, permit `site::stream:{*}:job`. |
| ORG_ID | Same organization as BE, defaults to `default` |
| JARVIS_URL | Private BE tools origin, e.g. `http://be:8002`. Use the release-specific Service in Helm. |
| LIBRECHAT_URL | Same URL as BE. Requests with an Origin header require a single matching value. |

Configure the native LibreChat server as follows, adjusting DNS for Helm.

```yaml
mcpServers:
  jarvis:
    type: streamable-http
    url: http://mcp:8000/api/mcp
    startup: false
    serverInstructions: true
    headers:
      Authorization: "Bearer {{JARVIS_USER_KEY}}"
    requestHeaders:
      X-Jarvis-Conversation-Id: "{{LIBRECHAT_BODY_CONVERSATIONID}}"
      X-Jarvis-Message-Id: "{{LIBRECHAT_BODY_MESSAGEID}}"
      X-Jarvis-Parent-Message-Id: "{{LIBRECHAT_BODY_PARENTMESSAGEID}}"
    customUserVars:
      JARVIS_USER_KEY:
        title: Personal credential
        description: Managed during onboarding.
```

BE manages credentials and unique indexes on (org, digest) and (org, owner).
Every MCP request requires one personal bearer token. The gateway looks up
its SHA-256 digest in the active organization, ignores caller identity headers
and forwards only the verified bearer and stored binding to BE for tool
operations. Keep authorization headers out of proxy logs.

BE rechecks the credential, owner and permissions at `POST /internal/tools`.
The gateway passes through the authorized catalog and arguments, including
`alfred_routes` and `alfred_call`. The HTTP read timeout is 120 seconds.
A missing answer leaves the outcome uncertain. The gateway does not retry
requests or follow redirects.

## Tool access

Signed-in owners can discover tools before starting a turn. The catalog includes
private tools. Each direct and programmatic call passes through the same
registered handler before forwarding. A missing or unexpected catalog entry
is a contract error, except for sender tools that BE hides by permission.

- PUBLIC allows owner-scoped search, artifact retrieval, calendar and storage
  reads, private contact with the owner, restricted `send_message` requests,
  and writes to the exact path
  `morning-brief/state.json`.
- PRIVATE also allows other writes and deletion, calendar edits, platform-specific sender tools,
  connections, Alfred proxy access, restrictions, agent and schedule management.
  Add each new handler in `tools/` with an explicit `@register(scope=...)`.

Keep LibreChat Redis Streams enabled. The three headers correlate the conversation,
assistant response and user message with one running v0.8.9 chat job. MCP checks
the job's owner, tenant, runtime request and user message on each private call.
It rejects missing, conflicting or unavailable evidence. Never log the job data.

- Any authenticated owner's client using the stock interactive chat endpoint
  qualifies with a matching live job. The client may omit `clientRequestId`.
  Connector and trigger markers still prevent interactive access when a receipt
  is missing. Remote Agents API requests, event deliveries, regenerations and
  compactions do not qualify.
- Connector turns require the exact pending verified self DM and a current
  match on the primary version, configuration, route activation and peer.
- Scheduled runs require the native owner and conversation mapping, delivery key,
  occurrence, project, agent, revision and matching Jarvis approval predating
  the run. Use `schedule_upsert` with `private: true` to approve a revision.
  Edits invalidate approval. Leave native optional MCP consent disabled.

## Send a message

Any authenticated owner can request `send_message`. Supply the exact configuration
ID as `connector`, the destination `channel`, message `text`, sender `as` (`me` or
`assistant`) and `at` as an ISO 8601 timestamp with a UTC offset. Optional string
`context` can describe the request. BE validates the arguments, rechecks the
owner and applies Restrictions and destination freshness checks. Read `status`,
`description` and the matching `rule` (or null) in the result.

Ask leaves the proposed message unsent. Outside the verified primary DM,
BE forwards one private approval request to that DM with the original proposal
and verified origin. It uses no alternate route. In the primary DM, Ask stays
there without forwarding again. Queue acceptance does not confirm delivery.

The LibreChat skill for approval replies interprets the owner's
reply in the verified primary DM. If the owner clearly approves one identifiable
proposal, the skill calls `send_message` once more with the same sender,
configuration, destination, text and original `at`. BE rechecks current
authorization, Restrictions and destination freshness. Another Ask stops the
flow. Refusal, ambiguity, edits or an unverified reply do not authorize a send.

Only for this tool, MCP adds five fields alongside `arguments` on the private
request to BE. Caller headers and model arguments cannot set these fields.

- `private_turn` is a boolean from the same live checks used for PRIVATE tools.
  Missing or conflicting evidence yields false.
- `primary_turn` is true only for a verified current primary DM. Interactive
  LibreChat turns and approved private schedules leave it false.
- `origin_conversation` and `origin_message` identify the native conversation
  and current user message. A matching active connector receipt or schedule
  run retains these IDs even for PUBLIC calls. The IDs grant no privileges.
  Unknown origins yield two nulls and both trust flags are false.
- `owner_text` is the current user message from the verified interactive job
  or primary DM, for intent checking only. Scheduled runs, other sources and
  messages without an explicit user-authored marker supply null. The gateway
  withholds the whole text on recognized quotation or forwarding markers.
  Plain text without attribution cannot establish who originally wrote it.

## Search conversations and review recent imports

Use `search_conversations({"query":"travel budget"})` for ranked keyword
matches. Omit `query` for a chronological review. Start with
`search_conversations({})` for retained history or
`search_conversations({"after":"2026-12-23T06:00:00Z"})` to resume from
a completed checkpoint. An older message imported today appears in today's
review because the bounds use UTC storage time.

BE validates the optional `query`, `after`, `through` and `cursor` arguments.
It checks the verified owner and current source grants on every page.
There is no owner or source selector. The window excludes `after` and
includes `through`. Omit `through` to let BE freeze the cutoff on page one.

1. Process `records` and inspect `gaps` and `warnings` on each page.
   Pass the opaque, owner-bound `next_cursor` unchanged as `cursor` until
   it is null, even after an empty page. Keep the query and window fixed.
2. Chronological review includes authorized calendar coverage. Report
   unknown coverage. For split records, group `json_fragment` strings by
   `id` across pages and concatenate in `offset` order through `final=true`
   before parsing the JSON.
3. For Morning Brief, use chronological review. Save the returned `through`
   and updated tasks together only after the final page reports
   `complete=true` and all fragments have been processed. On failure or
   incomplete coverage, report the gap and preserve the previous checkpoint.

Both modes use Elasticsearch for imported records. Private RustFS originals
live outside the personal workspace and share the index entries' expiry
instant. `JARVIS_RECORD_RETENTION_DAYS` is a positive integer, defaulting
to 90 for new imports. Personal files and task state remain independent
of this expiry. MongoDB holds operational state such as grants and collector
checkpoints. Imported records and their object references stay out of MongoDB.

## Private storage

Use relative paths within your private directory. For example, write
`notes/today.txt` and open it again in a later chat using the same path.
The `jarvis` server exposes the following calls through BE's authorized
`tools/list` catalog.

| Tool | Example arguments | Action |
| --- | --- | --- |
| `storage_list` | `{}` or `{"path":"notes"}` | List the root or a directory. The default path is `""`. |
| `storage_read` | `{"path":"notes/today.txt"}` | Read a text file. |
| `storage_write` | `{"path":"notes/today.txt","content":"Café","create_only":true}` | Create a UTF-8 file only if absent. |
| `storage_delete` | `{"path":"notes/today.txt"}` | Delete one file. |

`storage_list` returns immediate children. Each entry in `files` has a path
relative to the owner's private root and the S3 `LastModified` timestamp
in ISO 8601 UTC with a trailing `Z`. For example, listing `notes` can return
`{"path":"notes/today.txt","last_modified":"2026-12-24T08:15:00Z"}` in
`files`. Entries in `directories` are relative path strings without timestamps.

For an update, pass the exact `etag` string from `storage_read` as
`if_match` with the path and complete new content. Use one condition
at a time. Both conditions are optional. After a conflict, read the file
again and reconcile changes before saving.

The gateway forwards the argument object unchanged. BE validates the
fields and supplies defaults using the same contract it advertises. BE resolves
the private root from the verified identity, normalizes paths and rejects
escapes. Bucket names, owner identifiers and S3 credentials are never tool
arguments. Configure RustFS access in BE only.

The gateway buffers each complete request and response in memory and
adds no file size limit. JSON escaping and the MCP envelope add overhead
to the UTF-8 content size. Keep files within BE and client limits.

Successful calls return BE's JSON output as MCP text. A non-object
argument produces JSON-RPC error `-32602`. BE rejections with a safe 4xx
detail return that message with `isError: true`. Server and transport
failures return a generic tool error. Check the file state before deciding
what to do after an uncertain write or deletion.
