# Jarvis backend

Build context is `be/`. The image runs `python -m jarvis api` on port 8000.
Use the same image with `indexer` and `scraper` instead of `api`. Each role
can have multiple replicas. Terminate HTTPS at the trusted ingress and route
`/api` unchanged. Disable request body, authorization, cookie and query string
logging there. Readiness path is `/api/health`. Offline Swagger UI lives at
`/api/docs` and serves its own assets under `/api/static`.

## Deployment

Use a separate database deployment and index per organization. This pilot runs
one organization per installation. Supply secrets from workload-specific Secrets.

* All roles use MONGO_URL (transaction-capable replica set, database jarvis),
  ENCRYPTION_KEY (a Fernet key shared across replicas), PUBLIC_URL (HTTPS
  origin), ELASTIC_URL (Elastic origin), and optional ORG_ID (default default).
  Preserve the encryption key for the lifetime of the database. Use encrypted
  volumes and TLS for Mongo and Elastic. Mongo stores encrypted document bodies,
  profiles, OIDC secrets, provider keys, Graph pages, checkpoints and refresh
  tokens. Operational IDs, grants, counts and routing metadata remain queryable.
* API and indexer use ELASTIC_CA_CERTS for a custom CA and ELASTIC_API_KEY
  (encoded token), or ELASTIC_USERNAME and ELASTIC_PASSWORD. Use scoped roles
  on jarvis-v1. API needs read. Indexer needs create_index, view_index_metadata
  and write. Keep Elastic inaccessible to end users.
* API requires OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET and ADMIN_EMAILS
  (JSON array). Register PUBLIC_URL/api/v1/auth/callback, authorization code
  with PKCE, client_secret_basic, RS256 or ES256, verified email and a
  tenant-specific issuer. Restrict sign-in to the organization at the IdP.
  Admins can change the issuer and administrator list. Updates revoke sessions.
  The Mongo configuration supersedes bootstrap values. Restrict outbound access
  to approved identity providers. For emergency recovery restore trusted bootstrap
  settings, invalidate sessions and remove the affected organization SSO row.
* Optional OTEL_EXPORTER_OTLP_ENDPOINT enables HTTP OTLP traces and counters.
  Instrumentation records operation names, route templates and response codes.
* Configure PRODUCERS as a JSON array of objects with token (at least 24
  characters, random) and sources (array of authorized source IDs). Use distinct
  tokens and exclusive source ownership. Authorization is Bearer on ingestion.
  Revoke credentials by removing the grant and rolling the API replicas.

## Ingestion and access

POST /api/v1/ingest takes one record. This pilot accepts inline content only.

    {"source_id":"mail","record_id":"42","source_version":1,
     "operation":"upsert","provenance":{"provider":"graph"},
     "content":"Example","access":{"resolved":true,"users":["<Jarvis user ID>"]}}

Use the id from GET /api/v1/me. A delete omits access and content. Versions
are increasing positive signed 64-bit integers per record. A Mongo transaction
persists the identity receipt, latest record and indexing flag before returning
200 with status accepted or duplicate. An unseen older version is acknowledged
without changing the winner. Conflicting reuse returns 409. Retry transport
errors, 429 and 5xx with identical data. Correct authorization or validation
failures before resuming. Keep receipts and tombstones for replay protection.

A missing user, empty grant or unresolved access withholds the whole record.
Submit a newer version once resolved. Indexing leases expire after 60 seconds.
Elastic external versions prevent stale writes. Search filters by the caller,
then checks Mongo again for the current version and exact grant before returning
content. Deletes and revocations therefore apply while indexing is pending.
Only trusted producers may assert grants. Avoid secrets in submitted content.

## Delegated Outlook

Supply INGEST_URL (HTTPS origin) and GRAPH_SOURCES (JSON array). Each object
needs source_id, tenant, client_id, client_secret, refresh_token, token (the
producer token), user_id (linked Jarvis identity) and optional interval_seconds
(default 300). Provision delegated Mail.Read and offline_access for the mapped
mailbox. Only use approved bindings. Each source owns one Inbox and indexes
subject and preview. Never reuse its ID for another mailbox. A lease protects
each source. Pages and rotated refresh tokens are encrypted. A page is replayed
with identical versions until every submission is acknowledged. Permanent
ingestion errors set blocked on the scrapers row. After correcting the cause,
unset blocked and set due to the current BSON date. Preserve pending and version.
Expired Graph delta tokens require operator reconciliation of removed records
before a full resync. Removing a source stops synchronization, so issue deletes
for its records before decommissioning.

## User integrations

Browser mutations require an exact Origin matching PUBLIC_URL. Session cookies
are Secure, HttpOnly and SameSite=Lax. SSO and analytics require admin status.
GET /api/v1/settings reveals key presence only. POST /api/v1/litellm/chat takes
model and prompt. Set LITELLM_URL to the HTTPS proxy base. With LITELLM_MASTER_KEY
a missing key triggers generation for the signed-in principal and one retry.
Otherwise show MISSING_KEY_MESSAGE and collect the reply in a secret field.
Submit it only to PUT /api/v1/settings/litellm as api_key, then retry the
original prompt. Never forward the key reply as chat text. No shared agent
identity is inferred.

Set LIBRECHAT_URL and SKILL_CLIENTS, a JSON object keyed by Jarvis user ID.
Each entry supplies token_url, client_id, client_secret and optional scope.
Allowlist each machine client for exactly that user's existing LibreChat tenant
and account. POST /api/v1/skills takes name, description, body and optional
alwaysApply. PUT /api/v1/skills/{id}/files/SKILL.md takes content and
expectedVersion. Select the skill on the intended agent in LibreChat and
authorize unattended MCP separately. The beta management API and agent
activation require owner-approved pilot verification on the pinned release.
LibreChat owns agent sessions, MCP transport and Scheduled Chats.
