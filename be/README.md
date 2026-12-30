# Jarvis backend

## Site name

Set the nonsecret `SITE_NAME` on the backend and workers from Helm
`branding.name` or the local branding file's `name`. Omission defaults to
`Assistant`. Use printable text that stays nonempty after trimming and fits
the 998-character email subject limit including `Re: Welcome to `.
The name identifies new LibreChat welcome senders, Telegram linking codes,
generated mail subjects and newly created Mattermost token descriptions.
Existing messages and personal credentials stay unchanged. Approval proposals
use the fixed sender labels `Me` and `Assistant`.

## Compose development

Compose uses the `development` target for the API, indexer, scraper and
onboarding worker. It mounts `./be/jarvis` at `/app/jarvis` and
`./common/src` at `/app/common-src`, both read-only. The API also requires
`./connector/alfred` mounted read-only at `/app/alfred_connector`. The
development entrypoint watches the mounted packages and restarts the
running role on Python changes. Polling supports Docker Desktop mounts. The mounted Common package
takes precedence over the installed copy.

Rebuild and recreate the development containers once when switching from
the previous image, and after dependency, Dockerfile or entrypoint changes.
Ordinary Python edits need no rebuild. For a standalone development image,
build with `--target development` and supply the mounts for the chosen role.

## Trusted connector workflows

The API and scraper import fixed Python entry points under `jarvis/skills/`.
Each workflow pairs its operating policy in `SKILL.md` with the implementation
in `scripts/`. These are server code shipped with BE. User-installed LibreChat
skills cannot supply scripts or choose a Python module. The production
`COPY jarvis jarvis` and the development source mount include the policies,
scripts and protocol adapters. Keep the same process commands and mounts.

| Host | Workflow | Responsibility |
| --- | --- | --- |
| API | [Service grants](jarvis/skills/service_grants/SKILL.md) | Authorize and renew encrypted connector references |
| API | [Mattermost access](jarvis/skills/mattermost_access/SKILL.md) | Verify service identity and manage personal sync tokens |
| API | [Collection claim](jarvis/skills/collection_claim/SKILL.md) | Lease, heartbeat and finish personal imports |
| API | [Collection commit](jarvis/skills/collection_commit/SKILL.md) | Publish a page and advance its checkpoint |
| API | [Send message](jarvis/skills/send_message/SKILL.md) | Check Restrictions and authorize one destination read and send |
| API | [Email delivery](jarvis/skills/email_delivery/SKILL.md) | Lease service Inbox pages and grant individual SMTP deliveries |
| API | [Alfred artifacts](jarvis/skills/alfred_artifacts/SKILL.md) | Store and return paired originals |
| API | [Alfred transcript](jarvis/skills/alfred_transcript/SKILL.md) | Queue one private receipt for a stored transcript |
| API | [Alfred records](jarvis/skills/alfred_records/SKILL.md) | Authorize standalone Jabber and Outlook uploads |
| Scraper | [Graph Inbox](jarvis/skills/graph_inbox/SKILL.md) | Lease one page, publish changes and save a delta link |

Only the scraper runs the Graph collection loop. The Graph and Mattermost
adapters under `jarvis/adapters/` receive individual protocol inputs and have
no persistence or secret-store access. Native schedules remain in LibreChat.

## Release image

Build from the repository root with
`docker buildx build --target production --build-context common=./common --build-context alfred_connector=./connector/alfred -f be/Dockerfile ./be`.
The default final stage copies the backend and Alfred connector code and
includes the installed Common package. It has no reload entrypoint or source mount requirement.
CI publishes the BE image under its next patch version and pins that exact
tag in the BE Helm subchart for all four roles. Keep release tags immutable
in the registry.
The `common` context supplies `jarvis-common`. For local development install
`./common` alongside `-r be/requirements.txt` in the same environment.
The shared package owns Jarvis MongoDB document types, BSON encryption
helpers and indexes. The backend owns connections, encryption keys, queries
and HTTP schemas. LibreChat collections follow LibreChat's native schema.

Run `python -m jarvis api` for three sockets in one process with one lifespan.

| Port | Audience | Routes |
| --- | --- | --- |
| 8000 | Standalone connectors only | `/api/v1/internal/*` and `/api/v1/workers/*` |
| 8001 | Public API through ingress | All other public routes, including health, docs, Alfred and external ingestion |
| 8002 | Dedicated MCP gateway only | `POST /internal/tools` |

Route ingress only to 8001. Restrict the two private listeners to their
intended workloads at the network layer. The API selects routes by the
accepted socket's local port. Host and forwarded headers cannot select
another listener. Internal calls use no service bearer. Keep Jibre, private
connector HTTP endpoints and `/send` off public ingress as well.

Use the same image with `indexer`, `scraper` or `onboarding` instead of `api`. Each role
can have multiple replicas. Terminate HTTPS at the trusted ingress and route
`/api` unchanged. Disable request body, authorization, cookie and query string
logging there. Readiness path is `/api/health`. Offline Swagger UI lives at
`/api/docs` and serves its own assets under `/api/static`.

## Deployment

Use a separate database deployment and index per organization. This pilot runs
one organization per installation. Supply secrets from workload-specific Secrets.

* All roles use MONGO_URL (transaction-capable replica set, database jarvis),
  ENCRYPTION_KEY (a Fernet key shared across replicas), PUBLIC_URL (browser
  origin) and optional ORG_ID (default default). Preserve the encryption key.
  Keep operational state in MongoDB, including account bindings, grants,
  credentials, encrypted collector cursors and temporary turn routing.
* API, indexer and scraper use ELASTIC_URL and ELASTIC_API_KEY (encoded token)
  or ELASTIC_USERNAME and ELASTIC_PASSWORD. ELASTIC_CA_CERTS adds a PEM trust
  bundle to the dedicated Elasticsearch client, including at startup for
  HTTP origins. Keep Elasticsearch private. Grant read, write, maintenance
  and view_index_metadata on `jarvis-imports-v2` and grant the indexer
  create_index as well. If the new index was created during a rolling
  upgrade with incomplete mappings, the indexer needs manage on that index
  to register missing field definitions. Onboarding needs neither Elastic nor S3 credentials.
* In Helm, the Jarvis API reads its OIDC client and issuer from the
  [shared registration](../docs/helm-deployment.md#one-oidc-registration).
  OIDC settings come exclusively from the deployment. Every API deployment requires
  OIDC_ADMIN_GROUP. Only an exact match in the signed ID token's
  `groups` array grants admin access. The session and current membership must both
  qualify. Sign in again after upgrading.
  Use authorization code with PKCE, a nonempty email claim and RS256 or ES256.
  Administrators can sign in and configure groups before the first GS sync.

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
are increasing positive signed 64-bit integers per record. The current
generation in Elasticsearch orders writes. A matching retry resumes a
partial upload or returns duplicate. Reusing the current version with
different content returns 409. A stale version cannot replace a newer
one. Retry transient errors with identical data. A missing user, empty
grant or unresolved access withholds the entire record. Submit a newer
version to grant access later. Only trusted producers can assert these
grants. Keep secrets out of submitted content.

The indexer creates the index before the first write. BE reserves an
Elasticsearch generation with optimistic concurrency, encrypts the original
into an immutable object under `imports-v2/<organization digest>/`, then
publishes searchable content, provenance, source ID, recipients, object key,
storage time and expiry. Only a confirmed publication advances a collector
checkpoint. A delete or deny-all revision leaves a version marker. Realtime
reads check current grants, the encrypted object's permitted audience,
identity, generation and expiry. A grant may narrow after publication.
The marker and any outstanding cleanup keys live only in Elasticsearch.

## Microsoft Graph mail

In Overview, select **Add connector → Microsoft Graph**. Save a name,
Microsoft tenant ID or domain, application ID, client secret and sync interval. Register
the displayed web redirect URI `<PUBLIC_URL>/api/v1/graph/callback` in
Microsoft Entra. Authorize the Jarvis service mailbox. Repeat for additional
configurations. In **My Connections**, each owner separately authorizes
their own mailbox and may opt into Allow send. Personal authorization
requires a Microsoft mail address matching the signed-in owner's verified
email. Service mail never enters an administrator's or another user's
personal search. Neither flow requests calendars or downloads attachments.

Use [delegated authorization with PKCE](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow).
Request `offline_access`, `User.Read` and `Mail.Read`. Add `Mail.Send` for
service mail and explicitly enabled personal sends. Configure HTTPS or the
Microsoft-supported localhost redirect for local development. Exclude
callback queries from proxy logs. BE disables HTTP access logging, binds
single-use state to the initiating session and organization for ten minutes,
and redirects to the Jarvis root with only the flow and result. Keep app
secrets, refresh tokens, mailbox addresses and checkpoints encrypted in
MongoDB. The API uses `graph_oauth`, `channel_services` and `scrapers`.
The scraper also needs access to current identity and enrollment bindings,
the private outbound queue, analytics and the import stores.

- GET `/api/v1/settings/graph` returns `configs` and `redirect_uri`. POST
  accepts `name`, `tenant`, `client_id`, `client_secret` and `sync_interval_seconds`. PUT or DELETE
  at `/{config_id}` edits or removes a site. Omit an unchanged secret.
  Rotating it keeps grants and checkpoints. Use a new site for a different
  authorized tenant or application. POST `/{config_id}/authorize` returns
  the Microsoft sign-in URL in `url`.
- GET `/api/v1/platforms` includes each available Graph site. POST
  `/api/v1/platforms/graph/{config_id}/authorize` with `{"allow_send":false}`
  for read access or true to authorize sending. PUT
  `/api/v1/platforms/graph/{config_id}` with false disables sending immediately.
  DELETE the same path to revoke the local grant and cancel access. Removing
  a site revokes all of its local grants. Microsoft-side consent is managed
  separately. Reauthorization keeps the pinned Microsoft account.
- Run the existing BE scraper process. It imports each
  [Inbox delta](https://learn.microsoft.com/en-us/graph/delta-query-messages)
  into the expiring RustFS and Elasticsearch stores. Each record includes
  subject and available body up to 500,000 characters. Continuations are
  committed after publication. The next poll follows the site’s sync interval after
  the terminal page. A lost delta token starts a fresh isolated generation.
  Sync status is idle between successful polls, queued before work, running
  during collection or reconnect after permanent authorization failure.
- `contact_user` accepts `connector:"graph"` for a single Graph service
  site or its exact ID for a private message to the verified owner. Supply
  an explicit configuration ID to administrator `send_email_message` when
  a Graph sender is available. The scraper submits a queued message once.
  Use `send_message` with the exact Graph site ID and normalized destination address. A [sendMail acceptance](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-1.0)
  returns HTTP 202 and leaves delivery unconfirmed. Never retry an uncertain submission.
- Service Inbox turns start with messages received after the first observation.
  The scraper checks the immutable Inbox item, requires the top Exchange Online
  receiving trace, Microsoft composite authentication and exact From-domain
  DMARC pass. Use a receiving boundary that removes forged results and enforces
  sender mailbox identity. DMARC by itself establishes only domain alignment.
  Missing or ambiguous headers, alternate Reply-To, shared recipients, automated
  messages and list mail are excluded. This can exclude internal mail without
  authentication stamps. The scraper needs access to enrollment, people,
  DM mappings, sequences and channel receipts. It rechecks the original before
  a single Graph reply. A moved or missing original prevents reply.
- Explicit Graph sends use the selected mailbox lease and live Inbox and Sent
  Items pages. Both folders need complete history. Unstable reads or ambiguous
  ordering within a second block submission.

## Configured transport

Compose and Helm supply complete endpoint URLs. In Kubernetes, private
HTTP Service origins are the default and ingress terminates public HTTPS.
The backend follows the configured HTTP or HTTPS scheme without an origin
allowlist, transport switch, fallback or automatic downgrade. HTTPS uses the HTTP client’s default
certificate verification. HTTP exposes traffic, including credentials,
to observers on the network. Isolate private listeners and use trusted
networks for cleartext traffic.

Set JIBRE_URL, LIBRECHAT_INTERNAL_URL, JABBER_URL, TEAMS_URL and TELEGRAM_URL
to bare origins. Jabber, Teams and Telegram accept JSON at `POST /message`
and `POST /onboarding` on private port 8000 with one `X-Jarvis-Config-Id`.
A 200 response contains only `status`. The value `success` indicates submission,
`failure` indicates explicit rejection and `unconfirmed` leaves the outcome
unknown. Do not resubmit an uncertain write. OIDC discovery,
UserInfo, LiteLLM and skill authentication use their
configured URLs. Providers may enforce their own TLS requirements.
Microsoft Graph, its authorization endpoints and Graph continuation URLs
remain fixed to HTTPS. The connectors own Slack and XMPP transport.

## LDAP identity and OIDC authorization

Configure `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and
`OIDC_ADMIN_GROUP` in the deployment. There is no default issuer or provider in the API. Sign-in
redirects to the configured identity provider. Jarvis requests
`openid profile email groups` and discovers authorization, token, signing
key and UserInfo endpoints from the issuer. The issuer URL must be the same
in discovery, tokens, browser and container networking. The API uses
`client_secret_basic` where supported and otherwise accepts an advertised
`client_secret_post`. The API checks the signed ID token, including
issuer, audience, expiration, nonce and subject. Sign-in and session checks derive the user ID from the organization and
the trimmed, casefolded OIDC email. Neither requires a GS record or cohort. No email verification flag or custom claim is required.
Use only providers and messaging platforms where administrators control
account addresses. A user who can choose another person's email can
impersonate that person at first binding. Anyone who can choose their own
group claims can grant themselves privileges. Do not use a provider that allows either choice with real data.

For a private CA or self-signed issuer, mount its public PEM certificate
read-only in the API container and set `OIDC_CA_FILE` to the mounted path.
The API adds these certificates to HTTPX's normal trust roots for discovery,
JWKS, token exchange and UserInfo only. Certificate and hostname checks
remain enabled. An unreadable or invalid bundle stops API startup. Restart
the API after rotating the file. Configure browser trust separately.

Set `OIDC_ADMIN_GROUP` to an exact entry such as `/jarvis/admins` in the
signed `groups` array. Missing or malformed groups grant no admin rights.
The catalog checks the current `groups` array in UserInfo and requires the
same bound issuer and subject. LDAP groups determine onboarding cohorts,
never administrator authorization. Changing providers requires a fresh
sign-in and review of OIDC resource permissions and messaging routes.
Keep the LDAP email address and organization unchanged during an issuer switch.
Update the issuer on the API and LibreChat together. Register both
callback URLs. Existing sessions become invalid. An existing chat
owner or OpenID subject is never replaced solely on an email match. Review
any account conflicts before restoring access.

Jarvis derives each UID with `ldap_uid(org, email)`. GS trims and casefolds
the LDAP email and stores it encrypted in `people.email`. Changing the
normalized email creates a new identity. Existing account bindings never
transfer automatically. Reusing an address can expose the previous user's
data or block access through existing reservations. Do not recycle addresses.

The API and onboarding worker need read/write access to `identity_bindings`.
Each external ID and each LDAP account slot is reserved in both directions
using opaque digests. OIDC subjects are scoped to issuer, and native member
IDs to platform and instance. A missing account, changed email or expired
snapshot does not release a reservation. Deletion removes LibreChat owner
slots and retains OIDC and connector reservations. Conflicts require
administrator review. Never reset the collection to resolve a mismatch.

## Local browser origins

The local same-origin layout uses `JARVIS_LOCAL_HTTP=true`. Use
`PUBLIC_URL=http://<configured-host>:8080` for Compose. Use the configured public port
in both URLs below when present.
Set `LIBRECHAT_URL` to
`<PUBLIC_URL>/chat` on the same origin. Register
`<PUBLIC_URL>/api/v1/auth/callback` with the Jarvis OIDC client. Register the
LibreChat callback with its configured client. Local sign-in uses an LDAP-backed
OIDC provider through the same discovery flow as any other deployment.

Login, session and UserInfo cookies always use Secure and HttpOnly, including
deletion. The UserInfo cookie retains its __Secure- prefix. Local HTTP
requires a browser that accepts Secure cookies for the configured host.
Otherwise use HTTPS. Local login state is scoped to /api/v1/auth/callback
and the session to /api for both /api/v1 and /api/alfred. Sign in again if
the browser has a session scoped to the older /api/v1 path.
The gateway serves Jarvis at /, the API at /api and LibreChat
at /chat. Saved chat links use /chat/c/{conversationId}. Keep the flag
disabled outside this layout. It is independent of service transport.

## User integrations

Session-authenticated requests do not require an Origin header.
Session cookies are Secure, HttpOnly and SameSite=Lax. Analytics require admin status.
GET /api/v1/settings returns the signed-in owner's LiteLLM status and two
prompt fields. `system_prompt` contains only the personal override.
`onboarding_system_prompt` contains the saved onboarding default used for
new DMs when no override exists. Each field is an empty string when absent.
Neither includes the temporary verified trigger metadata.
Only submit keys through the signed-in settings form. Keep them out of
messages, prompts, logs and traces. See the credential lifecycle below.

Native Resources skills, keys and chat calls require LIBRECHAT_INTERNAL_URL.
For Resources, configure Jibre and grant the intended users LibreChat skill
use and creation permissions. Jarvis uses the pinned owner's native bearer
against the private service. The browser receives no LibreChat credentials.

The separate machine management routes below use SKILL_CLIENTS and may
fall back to LIBRECHAT_URL. Resources never uses those credentials.
Set SKILL_CLIENTS to a JSON object keyed by Jarvis user ID.
Each entry supplies token_url, client_id, client_secret and optional scope.
Allowlist each machine client for exactly that user's existing LibreChat tenant
and account. POST /api/v1/skills takes name, description, body and optional
alwaysApply. PUT /api/v1/skills/{id}/files/SKILL.md takes content and
expectedVersion. Select the skill on the intended agent in LibreChat.
The beta management API and agent
activation require owner-approved pilot verification on the pinned release.
LibreChat owns agent sessions, MCP transport and Scheduled Chats.

## Cohorts and mining

Run the same image with `python -m jarvis onboarding`. The worker needs no OIDC settings.
Supply LIBRECHAT_URL on both and set
LIBRECHAT_MONGO_URL (including database), LIBRECHAT_ENDPOINT and LIBRECHAT_MODEL
on onboarding. Give it read access to LibreChat users and keys and write/read access to
conversations and messages. The API alone needs the OIDC client secret.

See [one-time onboarding](../docs/onboarding.md). Cohort settings are copied once.
Configure LDAPS, the search base, `emailAttribute` and a user filter containing
`{group}` in `gs.ldap`. Restrict the filter to members of the specified group. Reference an existing
Secret containing `LDAP_BIND_DN` and `LDAP_BIND_PASSWORD` with `gs.directorySecret`.
Only GS needs directory credentials. GS uses no OIDC settings or authentication
secrets. Use the same organization, database and encryption key for GS and BE.

Administrators list or create cohorts with GET or POST `/api/v1/cohorts`.
PUT or DELETE `/api/v1/cohorts/{id}` updates or removes a cohort. The API
generates the ID and returns it with the saved fields. Supply a nonempty
`group_ids` array, a nonblank `system_prompt` of up to 16,000 characters,
`onboarding_message`, `platforms` and a priority from 1 to 1,000,000 (default 100).
Grant the API read/write and onboarding read access to `cohorts`. The prompt
and message are encrypted. Editing a cohort leaves existing chats and
enrollment snapshots intact.

Any matching group qualifies. The lowest priority number wins. Equal
priorities are allowed and have no defined winner. Add a cohort with Default
(`null`) for walk-in replies. A verified DM uses Default only when no concrete
group matches, regardless of Default's priority. Default grants no membership
and does not trigger LDAP queries. Adding Default alone leaves waiting
walk-ins unenrolled and sends nothing. Each new verified DM retries selection
using the cohorts available at receipt. Enter exact group IDs manually before sync.
When no cohort includes Default, admins can configure a reply with
GET or PUT `/api/v1/admin/walk-in-error`. PUT accepts `{"message":"…"}`
up to 4,000 characters. Both return the saved override in `message` (empty
when unset) and `DEFAULT_WALK_IN_ERROR` in `default_message`. The UI placeholder
must match this default. Clearing and saving restores the default reply
“We couldn’t onboard you automatically. Please contact your administrator for access.”
Grant the API
read/write access to `walk_in_errors`, keyed by organization with encrypted
message text. A matching cohort or existing enrollment suppresses the reply.

GS queries members of configured groups only. Enter the exact LDAP value
expected by the membership filter. For example, if the filter uses
`(memberOf={group})` and the directory stores distinguished names, enter
`cn=engineering,ou=groups,dc=example,dc=org`. GS escapes the configured ID
as an LDAP filter value before substituting it directly into `{group}`.

GS writes encrypted people with source `gs`. The API reads group options
from all fresh `discovered_groups` records in this organization, even when
no cohorts exist. `GET /api/v1/discovery` returns these options as `groups`
with `id` and `name` for each entry. Group discovery uses
`digest(org, group_id)`. Cohorts reference group IDs in the same organization.
Changing the OIDC issuer does not change directory ownership. An expired
catalog returns no options. POST /api/v1/onboarding/direct takes uid and
cohort_id for explicit enrollment. Every `ONBOARDING_INTERVAL` seconds
(default 60), onboarding checks current GS members of configured LDAP groups.
Only concrete group matches qualify for automatic LDAP enrollment. The worker
queues invitations once per new enrollment. Provisioning continues
for existing enrollments, including walk-ins. Set the GS expiry longer than both cycles.

Store LibreChat `users.email` in canonical form (trimmed and casefolded).
Onboarding needs `listIndexes` on `users` and a visible, full, nonsparse
ascending index on `email` or `(email, tenantId)` with simple binary collation.
The worker waits for this index before provisioning or delivering messages.
It retries missing indexes and connection failures with backoff up to 60 seconds.
If the wait persists, check LibreChat startup and the index definition.
Jibre also requires uniqueness and a compatible OpenID binding index.
Neither service searches for alternative spellings.

Activation requires no prior sign-in. For an enrolled person without a
binding, onboarding calls Jibre's `POST /v1/token` with the normalized email.
Jibre creates a missing native account. Onboarding discards this initial
bearer and independently verifies exactly one active account by indexed
email lookup, including an exact match with the returned MongoDB owner ID.
Conflicting owners or bindings block provisioning. The worker reserves both
directions, seeds the deterministic welcome conversation and marks the
binding for API credential reconciliation. The API generates a personal
LiteLLM key when needed, stores it through the native LibreChat keys API
and confirms readiness. Configure API-only `LITELLM_URL` and
`LITELLM_MASTER_KEY` for generation. Explicit revocation still suppresses it.
Jarvis deletion removes the owner pin and leaves LibreChat untouched.

Jarvis provides one MCP server. Multiple skills can describe its tools.
Configure LibreChat’s `jarvis` server at the dedicated gateway’s private
`POST /api/mcp` with `Authorization: Bearer {{JARVIS_USER_KEY}}`. Onboarding
installs the owner’s random personal credential via Jibre-authorized
`POST /api/user/plugins` using `mcp_jarvis`, independently of LiteLLM.
Only the SHA-256 digest is stored in Jarvis. Reconciliation installs missing
credentials for eligible users, retries failed installs with fresh secrets
and leaves active credentials alone. New connector turns wait for installation.
The gateway forwards the proof to BE on port 8002. BE rechecks the active
digest, organization, UID, unique native owner and current enrollment
for every list and call. Account deletion removes the Jarvis credential and
leaves LibreChat untouched. Keep the private services isolated.

Authenticated catalog discovery needs no turn IDs. The gateway checks
PUBLIC or PRIVATE scope before each invocation. PRIVATE requires current
database evidence of the owner's interactive LibreChat UI turn, verified
primary DM or approved scheduled run. Missing evidence cannot grant PRIVATE.
Authorization stays in the server headers. Supply conversation, assistant
response and parent IDs through LibreChat request headers for correlation.

connect_platform returns a signed-in browser setup link. Only the Jarvis form
accepts credentials. mining_status and enqueue_mining operate on that user's
active grants. Keep credentials and tool headers out of logs and prompts.

The read-only `search_conversations` tool supports keyword and chronological
review. MCP initialization points to the installed Jarvis skills. Web, direct,
self and group turns use the same model-driven search. The model decides
when to call it. Each authenticated recipient gets private results. No
administrator bypass applies. The DM that triggers enrollment does not generate a model turn.

Use a printable `query` of 1–256 characters for relevance-ranked keyword
search. Both `results` and `records` contain up to eight excerpts with a
plain-text `snippet` of up to 360 characters, source, storage time, ID and
citation. Only authorized imported content qualifies. Calendar events appear
only in chronological reviews. Avoid sensitive queries. Likely credentials
are withheld. An empty result cannot establish that a conversation never
occurred. Keep queries and results out of logs and telemetry. See
[the review contract](#chronological-review-and-source-retention).

Set `CONNECTOR_CREDENTIAL_KEYS` on the API to a JSON object mapping every
enabled connector, including email, to a distinct random secret of at least
32 ASCII characters. Give each connector only its own `CREDENTIAL_KEY` and
a read-only `MONGO_URL` for `jarvis.connector_credentials`. These keys protect
stored credentials and never travel in HTTP requests. Keep the global
encryption key out of connectors. Set `JARVIS_URL` to the private BE origin
on port 8000. Slack requires a user OAuth token.

Mining and service email outbound claims return a random `credential_id`.
The encrypted document contains `job_id` and `credentials`. Each connector
checks the job ID and 60-second expiry before use. Email mining receives
only the IMAP password. The outbound service claim contains only the service
SMTP password in its encrypted payload. MongoDB expires temporary documents
by `expires_at`. Owner deletion removes them synchronously.

Workers POST to /api/v1/workers/{platform}/claim and then to
/{job_id}/heartbeat, /page or /finish under the same platform prefix.
Leases last five minutes. Only after publication of every item, recheck the
lease and commit the operational page receipt and encrypted checkpoint in one
transaction. The mining: source prefix is reserved. Disconnect removes the
grant and cancels work. Reconnecting creates a fresh grant lifetime.

## Explicit sending

Jarvis MCP `send_message` takes `connector` (exact configuration ID), `channel`
(native destination or normalized email), `text` (1–4000 characters), `as`
(`me` or `assistant`), `at` (reviewed ISO timestamp with offset) and optional
`context`. Only this gateway operation requires top-level `private_turn`,
`owner_text`, `primary_turn`, `origin_conversation` and `origin_message` from MCP.
Caller arguments cannot set these fields. Verified public turns retain their
canonical conversation and message IDs. Unknown origins have null IDs and
both flags false. IDs alone confer no privileges.
BE rechecks the personal credential and active owner. The result includes
`status`, `description` and the matching `rule` or null.

Personal Slack and Mattermost sends require the selected owner's exact
authorized channel and current account. Mail requires separate Allow send.
Jabber, Teams and Telegram lack personal sends. Service chat sends require
an existing verified owner DM or active authorized room. Service email targets
the owner or, for an active administrator, a verified directory recipient.
A service account cannot substitute for absent personal authorization.

`PERSONAL_SEND_URLS` maps connector names to private origins, defaulting to
`http://<platform>:8091`. A supplied map replaces defaults. Graph runs in BE.
For standalone connectors BE posts once to `/send` with `user_id`, `config_id`,
`channel`, `text`, `as` and `at`. Personal sends and both email senders submit
the same fields except text to `POST /api/v1/workers/{platform}/personal`.
The encrypted 60-second grant binds all five fields to `allow_send`, `config`
and `credentials`. Mail uses both endpoints, login and separate effective
SMTP and IMAP passwords. Service chats use the connector's own scoped session.
The sending session checks all newer messages immediately before submission.
HTTP 409 means stale and 424 means freshness unavailable. Neither sends.
Treat an uncertain result as potentially sent and do not retry.

## Private email, Outlook and Mattermost sync

My Connections preserves `?platform=email`, `?platform=outlook` and
`?platform=mattermost` through sign-in. The owner sees status and safe
configuration in GET `/api/v1/platforms`. Disconnecting removes the saved
secret and cancels current leases. A stale endpoint reports `reconnect`
and remains available for revocation. Credentials stay pinned to the saved
endpoint. A service edit changes only the server configuration.

* Enable `email` in CONNECTORS_ENABLED.
  Admin GET and POST `/api/v1/settings/email` list and create services.
  PUT and DELETE append `/{config_id}`. Mutations return 204. Configure
  name, imap_host, imap_port, smtp_host, smtp_port, username (sender mailbox)
  and password. Both ports use implicit TLS. Re-enter the password when changing
  the login or either endpoint. GET omits passwords. Supply `poll_interval_seconds`
  (1–120) for service mail and `sync_interval_seconds` (1–86400) for personal
  import. Set `trusted_authserv_id` to the receiving server hostname. It must
  strip forged results, prepend its own Authentication-Results and enforce
  sender mailbox identity within the authenticated domain.
* POST `/api/v1/workers/email/inbox/claim` with `{}` returns 204 or a service
  job, five-minute lease, temporary credential reference, configuration,
  service principal and checkpoint. POST `/api/v1/workers/email/inbox/{job_id}/page`
  with lease, checkpoint and up to 20 verified messages of at most 50,000
  characters. First poll and changed UIDVALIDITY send an empty page at
  UIDNEXT minus one. HTTP 204 commits progress and receipts together.
  Only current enrolled senders qualify. A configuration and Message-ID
  identify one turn. Each private thread keeps its own conversation.
  Only the completed matching answer enters the service outbox. Each job has
  a stable RFC Message-ID. Replies include subject, In-Reply-To and References.
* GET `/api/v1/platforms` returns one email row per available site and saved
  stale connection. Each row includes `platform`, `name`, `configured`, `status`,
  `continuous` and `config` with only `config_id`, `allow_send` and `smtp_inherit`.
  Names can repeat. Select the exact configuration ID. A changed endpoint
  returns `reconnect`. A missing or undeployed site returns `unavailable`
  so the owner can still revoke the saved connection.
* PUT `/api/v1/platforms/email` accepts
  `{"config":{"config_id":"…","allow_send":false,"smtp_inherit":true},"credentials":{"password":"…"}}`.
  Sending defaults off. SMTP inherits the IMAP password by default.
  Set `smtp_inherit` to false and provide `credentials.smtp_password` for
  an override. Re-enabling inheritance clears the override. Omit unchanged
  passwords on edits. New or changed endpoints require fresh passwords.
  Both logins use the verified owner email. Only admins control hosts and ports.
* POST `/api/v1/platforms/email/mine?config_id=…` queues one mailbox sync.
  DELETE `/api/v1/platforms/email?config_id=…` revokes one connection. Each
  site has independent jobs, leases, checkpoints and record IDs.
* The service mailbox sends private welcomes, repeat invitations and
  explicit `contact_user` messages to the authenticated owner.
  The administrator-only `send_email_message` tool and POST
  `/api/v1/settings/email/{config_id}/onboard` queue private contact
  to current verified recipients. Under `/api/v1/workers/email/outbound`,
  POST `/claim` grants a single SMTP attempt. POST `/{job_id}/result`
  requires its lease and a success boolean. Unconfirmed sends never replay.
* POST `/api/v1/platforms/mattermost/token` takes config_id, channel_ids,
  login_id, password and optional mfa_token. The API checks the verified
  Mattermost email against the owner, generates a personal token and signs
  out the temporary session. Only the encrypted personal credential persists.
  An existing manual token still uses PUT and explicit mining. DELETE or
  replacement attempts revocation of a generated token at its original site.
  Check Mattermost security settings if upstream revocation is unavailable.
* Slack, email and generated Mattermost connections report `continuous: true`,
  start immediately and queue a fresh job after each successful sync using
  the site’s configured interval.
  Rotating a Slack token with the same workspace, user and channels
  preserves the checkpoint.
* Outlook uses the Jabber upload contract below at `/api/v1/alfred/outlook/token`
  and `/api/v1/alfred/outlook/records`. The separate upload token is valid
  only for Outlook. The normalized `provenance.mailbox` must match the
  owner's verified directory email. Outlook records are private to that owner.

Root-relative Markdown links in skill messages and user-facing skill details
resolve against the public Jarvis origin. Verified buttons and confirmed links submit
`Onboard skill <name>` using the stored offer name. Typed replies retain
their original text. Highlighted skills install before the welcome. Replies
do not look up or install skills. LibreChat uses the owner's native skills
to guide the private response.

## Private messages from Jarvis

`contact_user({text, connector?, channel?})` queues one explicit message
from Jarvis to the authenticated MCP owner, including during a native
scheduled chat. Supply 1–4000 nonblank characters. No recipient, group,
thread, sender override or personal account is accepted. LibreChat UI
answers and scheduled chat output are never relayed automatically.

Use `contact_user({"text":"Your brief is ready","connector":"email"})`
to email the verified owner from the organization's sole configured Jarvis
service mailbox. With multiple mailboxes, set `connector` to the exact email
configuration ID instead. Omit `channel` entirely. Email requires a deployed
connector, a matching service configuration and a verified owner email
different from the service address. No personal SMTP grant is involved.
BE checks the owner binding, enrollment, MCP credential, recipient and
mailbox configuration again before granting the SMTP attempt. Email uses
the single-attempt outbound queue described above and never falls back to a DM.

For DM delivery, omit both routing fields or leave them blank for the current primary
connection. With no primary, the usual eligible private DM destinations
apply. An explicit connector selects a configuration ID or an unambiguous
platform (`slack`, `mattermost`, `jabber`, `teams`, `telegram`). A channel
identifies a previously verified owner DM. The combination must resolve
to one destination. Explicit routing cannot fall back to another account
or channel. BE rechecks the credential, enrollment, owner and destination
when a connector claims the message.

The response `{"status":"queued","id":"…"}` acknowledges the committed
queue entry only. Issue multiple calls sequentially. Each owner’s DMs
are claimed in sequence per configuration, one outstanding send at a time.
Different destinations progress independently. Connector reports distinguish
successful submissions, definitive failures and unknown results. After five
minutes without a report, the queue consumes that claim as unknown. Do
not repeat an uncertain call. Native acceptance does not prove delivery
or that the user has read the message.

## Native scheduled chats

An owner can request a daily chat or select **Task Management** during
onboarding. The selected offer enters the normal private conversation so the
assistant can ask for missing workdays, timezone, holiday rules or a saved
agent. The **Jarvis - Scheduled Tasks** and **Jarvis - Localize** skills
guide setup. Importing a skill alone creates no schedule.

The `jarvis` MCP server requires PRIVATE access for schedule management and agent creation.

- `schedule_list({})` returns schedule summaries including `private`, owned saved agents and project requirements.
- `schedule_upsert` takes `name`, `prompt`, `timezone` (IANA) and `time` (HH:MM).
  Omit `workdays` for daily runs or specify unique weekday codes from
  `sun`, `mon`, `tue`, `wed`, `thu`, `fri`, `sat`.
  Optional `agent_id` and `project_id` select the owner’s saved agent and project.
  The optional boolean `private` defaults to false on each upsert, including updates.
  Use false for Morning Brief and true for RSI. The name alone grants no privilege.
- `agent_create({name,instructions})` creates a saved agent with Jarvis tools or
  reuses an exact owned match. It returns `agent_id`, `name` and `created`.
  Configure `LIBRECHAT_ENDPOINT` and `LIBRECHAT_MODEL` on the API and onboarding
  worker. Grant native agent use, creation and Jarvis MCP access. Review a
  same-name conflict in LibreChat before proceeding.

Set `JARVIS_CODE_EXECUTION_MODE` on BE to match the LibreChat deployment.
Omitting it selects `disabled`. Invalid values stop startup. In disabled mode
`agent_create` accepts only `name` and `instructions`. With `nsjail` or
`microvm`, the same request still creates a direct-call agent. Two optional
fields are available when the interpreter is enabled.

- `execute_code` is a boolean, default false. Set it to true for Run Code.
- `programmatic_tools` defaults to an empty array. A nonempty selection
  requires `execute_code` set to true. Use distinct bare names from the
  owner's current Jarvis `tools/list`, such as `["search_conversations","storage_read"]`.

BE retains direct access through the Jarvis wildcard and adds `execute_code`
to the native agent's tools when requested. For each selected tool, BE sets
`tool_options.<name>_mcp_jarvis.allowed_callers` to `["direct","code_execution"]`.
See the LibreChat v0.8.9 [agent controller](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/api/server/controllers/agents/v1.js)
and [tool options schema](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/packages/api/src/agents/validation.ts).
Selection grants no additional permissions or unattended consent. LibreChat
applies its runtime policy. MCP checks the same scope for direct and
programmatic calls, and BE checks the owner on each tool call.

If execution is unavailable, use authorized direct calls. Omit both options
when creating a direct-call agent. BE checks the saved configuration and
leaves existing agents unchanged. If LibreChat filters the requested settings
or a name conflicts, review the saved agent before choosing another name.

Without an agent ID, BE keeps
the existing agent or uses the sole owned agent. Ambiguous names require
review in LibreChat. Each write uses the verified owner's Jibre authorization
and the [v0.8.9 schedule routes](https://github.com/danny-avila/LibreChat/blob/v0.8.9/api/server/routes/schedules.js).
BE matches the owner's schedule by name, uses a stable `clientRequestId` on
creation and checks `expectedConfigRevision` on changes. Confirm only a
verified native result with a future `nextRunAt`. Recheck the list after an
uncertain response.

Keep optional LibreChat `mcpConsent` disabled. The private flag stays in Jarvis.
BE stores the organization, owner, native schedule ID, revision, approval time
and a hash of the native definition in `private_schedules`. The digest covers
the name, prompt, agent, cadence, timezone, target, project, files and enabled
state from the [native response](https://github.com/danny-avila/LibreChat/blob/v0.8.9/packages/api/src/schedules/handlers.ts).
Resolve existing attachments or native consent before approving a private run.
A native edit invalidates approval even when the previous text is restored.
MCP checks the current definition and the [active run](https://github.com/danny-avila/LibreChat/blob/v0.8.9/packages/api/src/schedules/fire.ts)
for the same revision, owner and conversation. Approval cannot elevate an
earlier run. A public upsert clears approval. Jarvis user deletion removes
these approvals and leaves native schedules untouched.

Enable Scheduled Chats, grant USE and CREATE, and choose an agent configured
for the required tools. LibreChat owns execution. A scheduled conversation alone does
not save action items or deliver separate messages to connectors.

## Alfred desktop pairing

Forward WebSocket upgrades for `/api/alfred/ws` to BE port 8001. Uvicorn
uses wsproto. The MCP tool `alfred_routes({})` lists the owner’s connected
devices and advertised prefixes. Use `alfred_call({device_id,prefix,payload})`
with `{"method":"tools/list","params":{}}` to discover a route’s tools or
`{"method":"tools/call","params":{"name":"…","arguments":{}}}` to invoke one.
The connector verifies the current device, session and prefix on each call.
A timeout leaves the result uncertain. Do not replay it.

The API includes the `alfred_connector` router at its own `/api/alfred`
paths. The desktop starts a ten-minute pairing with POST `/pair`, keeps
its credential in the OS store and opens Jarvis with the one-time state.
The signed-in browser posts the state to `/preview` and, after explicit
confirmation, `/register`. No device credential passes through the browser.
GET `/devices` and DELETE `/devices/{id}` are owner-only. The desktop uses
its bearer credential at GET `/status` for pending (202), registered (200)
or unavailable (403). Deleting a Jarvis user removes that owner's device
registrations in the same revocation transaction. Device registration is
separate from the personal upload tokens below.

POST `/api/alfred/ingest` accepts an array of `metadata` and `data` pairs.
For each ordinary file supply `metadata.original_path` as an absolute POSIX
or Windows path (including UNC), without NULs, and `metadata.file_revision`
as an integer from 1 through 9223372036854775807. Omit `transcript_id`.
The server derives a stable ID from the organization, owner, paired device
and exact path spelling, including case. The server never opens this path.
Results follow input order and can repeat the same ID.

Increment the revision when staging new content or metadata. Retry an
uncertain upload with the unchanged revision and payload. A higher revision
replaces both fields. An identical replay leaves expiry unchanged. Conflicting
content at the current revision fails. Older revisions cannot overwrite a
newer file. Expiry leaves a revision and identity check in place. Only a newer
revision of that file can publish again at its ID.

For one completed transcript, send a one-element array only to
`POST /api/alfred/transcript`. Alfred generates `metadata.transcript_id`
once as `alfred-` followed by 32 lowercase hexadecimal UUID4 digits.
On success `ids[0]` is that ID. Retry with the same device, owner, metadata
and data. A conflicting upload fails. A matching retry reuses the original
and its private receipt without extending retention or repeating a completed
or failed turn. Expired originals remain unavailable.

After upload the connector calls the BE
inbound function in a device-checked transaction. Each transcript gets its own
private LibreChat conversation. The native turn contains the artifact ID,
quoted metadata and a request to load the appropriate skill. The returned
`conversation_id` and `message_id` identify the queued turn. The answer stays
in the owner's LibreChat conversation.

The read-only MCP tool `artifact_get({"id":"alfred-…"})` returns the
confirmed original with metadata. BE derives the owner from the current
LibreChat binding. Search limits Alfred sources to the owner's active
devices and rechecks the exclusive owner and current device before returning
a hit. The onboarding process needs read access to `alfred_devices` to
recheck the grant before submitting the turn.

The Alfred onboarding selection links to the public frontend paths
`/static/alfred/Alfred-Setup.exe`, `/static/alfred/Alfred.dmg` and
`/static/alfred/alfred-linux`. The deployment supplies the installers.

## Jabber fallback

Verified onboarding permits local Alfred imports. The backend never
logs in to personal Jabber accounts.
The API excludes Jabber from worker claims and platform mutations.

Use the signed-in Connections page to POST /api/v1/alfred/jabber/token.
Only this response contains the upload-only token. GET reports configured
and DELETE revokes it. Rotation replaces the previous digest. Alfred sends
the bearer token to POST /api/v1/alfred/jabber/records with
record_id, content and provenance. Jarvis derives owner, source and ACL,
checks active entitlement, and accepts identical replays as duplicates.
A changed payload for the same owner and record ID returns 409.

For outbound messaging configure JABBER_URL as `http://jabber:8000`
under the private service transport policy above.
Keep the internal service private and use network policies. Use private HTTP for in-cluster JARVIS_URL and configure XMPP transport on the connector.

Admins create dedicated accounts at `/api/v1/settings/jabber`. Supply a bare
JID, fully qualified server hostname and password. Changing the host or JID requires
the password again. The API validates the destination before returning
the credential ID. The connector checks resolved addresses and verifies TLS.

Set `search_jid` in the admin form to a trusted XEP-0055 directory domain
such as `search.example.org`. It receives identity lookup requests. Enter
a DNS name without a user, resource, port or URL scheme. The API lowercases
the domain and includes it in admin and internal configuration. An empty
value disables directory lookup.

The send_jabber_message tool requires a uniquely linked LibreChat owner,
a current Jarvis admin session and a bare recipient JID. Calls submit once
with recipient and text (up to 4000 characters). Submission does not establish
delivery. Never retry an unconfirmed send automatically.

## Microsoft Teams

Teams is disabled by default. Enable `teams` on the API and onboarding worker.
Set `TEAMS_URL` on the API to the connector's private origin on port
8000. The connector uses `JARVIS_URL`, `JARVIS_CA_FILE` when needed and a
read-only `MONGO_URL` for `connector_credentials`. No personal Teams
ingestion or account setup tool is exposed.

Administrators manage `/api/v1/settings/teams` using the account endpoints below.
POST and PUT accept `username` (dedicated work email), `password` and `region`. Omit
the password only when retaining the same account. GET returns
`configured` and the public fields. The encrypted password is available
to the connector only through its scoped credential ID.

Choose the Teams Web region in the administrator UI. The API accepts
`emea` (default), `amer` or `apac` and returns `region` in both admin and
internal configuration. A region change keeps the same service identity,
password and chat mappings. The connector refreshes its credential ID
on configuration reload. There is no deployment or environment setting.

The private configuration endpoint is `GET /api/v1/internal/teams`.
Use `instance=teams`, the normalized service username as `account` and
as the service member, and `8:orgid:<lowercase UUID>` for native peers.
Organizational direct and invited group chats use native `19:` IDs ending
in `@thread.v2` or `@unq.gbl.spaces`. Use decimal message IDs. The
`cursors` map returns checkpoints by native chat ID for this service
activation. Refresh membership through /channels before delivery and
advance /cursor per channel only after acknowledgment.

Automatic and repeat invitations use private `POST /onboarding`. The Jarvis `send_teams_message` tool requires an active
administrator session and a unique verified owner. It accepts a work
email and text up to 4,000 characters. The same checks apply to all triggers.

## Telegram

Enable `telegram` in `CONNECTORS_ENABLED` on the API and onboarding worker.
Set `TELEGRAM_URL` on the API to the private connector endpoint
(e.g. `http://telegram:8000`). The connector needs
read-only MongoDB access to `connector_credentials`. The API needs read/write
access to `telegram_links` and `telegram_keyboards` and HTTPS access to `api.telegram.org` for
`getMe` when a user requests a link.

Add each bot separately at `/api/v1/settings/telegram`. The administrator
supplies the BotFather token in `bot_token` and an optional display name.
GET returns the numeric prefix as a string in `bot_id` and omits the secret.
Token rotation for the same bot preserves links and polling progress.
Switching bots requires a fresh personal link. A private chat ID alone
cannot prove continuity across bots.

Send a private message or plain `/start` to onboard through Default.
No domain account, email or prior sign-in is required. The first matching
DM triggers only the welcome. Each later DM can start a conversation.
If Default is missing, the sender gets the configured walk-in error on
each new DM until a cohort matches. Telegram groups and channels are ignored.

Standalone identity uses the organization and verified numeric Telegram ID
across bots. The admin overview displays `Telegram <ID>` and `telegram_id`.
Each bot keeps its own private channel, history and delivery authorization.
Only bots contacted by this person are eligible. The reserved address
`<uid>@telegram.jarvis.invalid` is used only for downstream LibreChat,
Jibre and LiteLLM provisioning and inference. Jarvis excludes this domain
from directory matching, sign-in, invitations and connector identity evidence.

**Optional account linking.** In My Connections, choose Link Accounts for
the desired bot. GET `/api/v1/settings/telegram/links` lists `configs` with
`config_id`, `name`, `linked` and `pending`. POST `{"config_id":"…"}` to
the same path for a five-minute link. Opening it and pressing Start on
Telegram consumes the nonce and sends a private eight-digit code. Confirm
the displayed Telegram ID and enter that code in your own signed-in browser.
Do not share the URL or code. The pending claim contains `claim_id` and
`telegram_id`. POST both with `config_id` and `code` as strings to
`/api/v1/settings/telegram/links/confirm` (204). Five wrong guesses exhaust
the claim. Issuing another link replaces the pending request.

Confirmation affects only future DMs on that bot. It retires queued
standalone deliveries to that chat and keeps the prior owner's credentials
and conversations separate. A different domain pairing is rejected.
Other bots remain independent and require their own confirmation.

After enrollment Telegram messages go to LibreChat unchanged, except for
the dedicated account-linking challenge.

### Telegram welcome buttons

The API sends a parallel `callback_data` array of opaque tokens alongside
the original ordered `skills` and `text` in Telegram's private HTTP call.
The connector attaches one inline button per skill to the last welcome
chunk. An empty array means no keyboard. For more than 100 skills, each
consecutive batch of up to 100 has its own keyboard on its last chunk.
Only the first batch includes the cohort text. Each keyboard binds to its
own post and has its own version. The connector uses its existing long poll
for callbacks and needs no additional MongoDB permissions.

All three POST operations below use
`X-Jarvis-Config-Id` under `/api/v1/internal/telegram/buttons`.

* `/bind` accepts `revision`, `bot_id`, `chat_id`, the final sent
  `message_id` and the first button's `callback_data`, all strings.
  Repeating the same binding returns 204 without extending its 24-hour
  lifetime. Another message cannot replace the bound post.
* `/click` also requires `sender` and Telegram's `callback_id`. It checks
  the selected token, private recipient, bot, configuration, original
  post, current account binding, enrollment and expiration. A single
  transaction consumes that action and queues `Onboard skill <name>` as
  a normal user message. Each click has a distinct receipt, even on the
  same post. A rejected transaction leaves the action available.
* `/state` accepts the same fields without consuming anything. Both
  operations return `accepted`, `version` and the remaining ordered
  `buttons` with `text` and `callback_data`. A duplicate click returns
  `accepted: false`. The connector acknowledges the callback, serializes
  edits and checks the latest version after each edit. An empty list
  removes the keyboard.

Account linking invalidates the standalone user's keyboards for that bot.
User deletion, configuration removal and bot replacement invalidate their
affected keyboards. Expiry is enforced at request time and a TTL index
removes expired documents.

### Telegram polling and sends

GET `/api/v1/internal/telegram` returns `bot_id`, `instance`
(`api.telegram.org`), `credential_id`, `revision`, `receive_since` and
`cursor`. The first config fetch or link issuance persists the read start.
The connector posts private messages to `/inbound` using the sender ID
as the channel ID and the sender and bot IDs as members. After each handled
or ignored update it posts `revision`, `instance`, `previous` and `cursor`
to `/cursor`. The cursor is the next update offset as a decimal string,
initially null. A stale revision or previous offset requires a refresh.
Deleting a user removes pending links and active mappings while retaining
the bot's independent poll position.

Telegram invitations use `POST /onboarding` with the verified numeric
`recipient` in place of email, plus `instance`, `account`, `text`, `skills`
and `callback_data`. The administrator tool `send_telegram_message` accepts a verified
numeric recipient and text up to 4,000 characters. Specify `config_id`
when multiple bots are available. Bots without a verified private recipient receive no invitation.

## Dedicated Jarvis accounts

Set `CONNECTORS_ENABLED` on the API and onboarding workloads to a JSON array
of deployed IDs from `slack`, `jabber`, `mattermost`, `teams`, `telegram` and `email`. It defaults to `[]`.
Helm derives the array from each connector's enabled flag. Keep Compose
profiles and this array aligned. Admin GET `/api/v1/settings/connectors`
returns deployed connector IDs plus `graph`, which runs in the BE scraper.
Deployment makes a connector available to add. It does not create an account
or turn on sending or receiving. Removing an ID prevents configuration and
routing while retaining saved accounts and queued messages. Alfred's local
archive upload remains independent of the Jabber connector.

Administrators connect services in Overview. Personal Slack and Mattermost
mining and Alfred uploads are separate. Use
GET `/api/v1/settings/{platform}` to list `{configs:[...]}`. POST to the same
address to create an account (201 with `{config_id}`). Append `/{config_id}`
to update with PUT or remove with DELETE (204). Saving activates sending and receiving
immediately, subject to authorization. Removing the account stops both.
POST and PUT accept an optional `name`. The API trims surrounding whitespace
and accepts 1–100 characters. Omit it on creation to use the platform display
name or on update to keep the current name. Duplicate names are allowed.
GET returns the current name for each configuration. To rename an account,
PATCH `/api/v1/settings/{platform}/{config_id}` with `{"name":"Support"}`
(204). This changes only the display name. It preserves credentials, routes,
worker revisions and invitations. Use `config_id` for identity.
Different accounts can share a native instance.
Each opaque ID isolates credentials, identity bindings, routes, cursors,
conversations, invited rooms and invitation jobs. Removing or replacing
an identity clears its routing state. Jabber, Teams and Telegram MCP sends accept
`config_id` and require it when multiple accounts are available.
Chat settings identify each room by account and config_id.
The API stores credentials encrypted, omits secrets on GET and retains an
omitted secret only for the unchanged service identity.

| Platform | Dedicated account fields | Identity instance |
| --- | --- | --- |
| telegram | bot_token | api.telegram.org |
| teams | username, password, region | teams |
| jabber | jid, host, search_jid, password, muc_domains | lowercase server host |
| slack | team_id, user_id, token, app_token | exact workspace team_id |
| mattermost | base_url, token | verified admin-entered site |

### Connector intervals

In Overview, supply whole seconds for every applicable interval on creation
and full PUT. GET returns the stored values. Chat connector PATCH accepts a
name and/or intervals and preserves omitted fields only if the resulting
configuration is valid. The API rejects missing, unsupported, fractional,
boolean and out-of-range values. A malformed saved interval is a configuration
error and cannot provide a worker schedule.

| Platform | Required `poll_interval_seconds` | Required `sync_interval_seconds` |
| --- | --- | --- |
| Slack | 1–120 | 1–86,400 |
| Mattermost | 1–120 | 1–86,400 |
| Teams | 1–120 | — |
| Jabber | 1–120 for directory refresh | — |
| Telegram | 1–20 for long polling | — |
| Email | — | 1–86,400 for IMAP |
| Microsoft Graph | — | 1–86,400 for both service and personal Inboxes |

The internal service settings and identity publication responses include
`poll_interval_seconds` at the top level. XMPP, Socket Mode, outbound jobs,
protocol heartbeats and retry policies run independently. Intervals are
stored outside encrypted account settings and their fingerprints. An interval
edit preserves existing connections, cursors, grants, revisions and deliveries.

The scheduler measures recurring waits from the last successful sync.
It checks the current interval on subsequent worker polls, including during a
wait. An active lease, a retry or an immediate continuation retains its own
deadline. Actual start time also depends on worker availability.

For Slack, GET `/api/v1/platforms` lists `sites` with `config_id`, `team_id`,
`name` and bot `account`. Submit `config_id` with the matching `team_id`,
personal `user_id` and `channel_ids` inside the PUT `config` object. Every
personal Slack grant and collection claim requires an explicit `config_id`
of 32 lowercase hexadecimal characters. BE checks the organization, owner,
saved ID, selected service and workspace before granting work. Missing IDs,
mismatched workspaces and deleted services fail with a configuration error.
The worker receives the ID in `config.config_id`. Neither an inferred site nor
a substitute cadence can authorize a claim.

### Slack service credentials

When Slack is deployed, administrators can POST `{"token":"…"}` to
`/api/v1/settings/slack/verify` with a bot (`xoxb-`) OAuth
token. Jarvis calls Slack's `auth.test` over HTTPS and returns only `team_id`
and `user_id`. This lookup saves nothing and runs separately from creating
or editing a connection.

Every Slack service account requires both a bot OAuth token (`token`, `xoxb-`)
and an app-level token (`app_token`, `xapp-`) for the same Slack app.
Enable Socket Mode and interactivity and grant the app token
`connections:write`. The settings API never returns either secret.
On an edit, omit a token to retain its saved value. Supply a new bot token
when changing the workspace or bot identity. Empty strings and explicit
nulls are rejected.

The Slack connector receives both `credential_id` and `app_credential_id`
references for the encrypted credentials. Applying a changed configuration
or removing the account revokes both previous references.

For Mattermost, add the connector in Overview. No site environment variable
or setup script is required.

1. Enter the browser-facing HTTPS site URL including any path prefix and a
   token from the dedicated account. POST `base_url` and `token` to
   `/api/v1/settings/mattermost/verify` to check `/api/v4/users/me` without
   persisting anything. The response contains `username` and `user_id`.
2. Confirm the username. POST both fields to `/api/v1/settings/mattermost`.
   Creation verifies the account again. Editing uses PUT with the site,
   token and optional name. It returns 204 without a provider request.
   GET returns the site, configuration ID and resolved username when available.
   DELETE disconnects the account.
3. Reconnect legacy accounts and personal imports without a verified site.
   The Mattermost entry in `/api/v1/platforms` lists `sites` with config_id,
   base_url and account. Include the chosen config_id with channel_ids
   when saving a personal import. Credentials remain bound to that site. After
   a site change, users must reconnect before importing from the new site.

Both API and worker must reach the same site and trust its TLS certificate.
Verification checks all DNS answers and connects to a vetted address while
preserving the hostname. It allows intranet addresses, rejects loopback,
link-local and metadata destinations, and follows no redirects. Restrict
egress to trusted networks. Only the local development override permits
`http://localhost:8080/local/mattermost` through isolated loopback listeners.
Invalid sites and rejected tokens return 422, failed upstream verification
returns 502 and duplicate accounts return 409.

GS supplies authoritative LDAP addresses. Each connector matches native
account addresses using the same trim and case-fold rules. Missing, expired
and duplicate matches are excluded. A conflicting native identity rejects
the whole publication before any new route or send can be authorized.

The backend owns connection setup. Only the API reads and writes the
master-key-encrypted account in `jarvis.channel_services`. After checking
the configured account, endpoint and scope, both
configuration and identity responses return `credential_id` instead of a
platform token or password. This document holds the dedicated account secret.

Give each connector a separate `MONGO_URL` with only MongoDB `find` on
`jarvis.connector_credentials`. Grant the API read/write on that collection.
Never give connectors the API MongoDB login or master encryption key. The
trusted connector host resolves each fresh reference promptly through
`jarvis_common.sessions.service_credential` or `service_credential_async`.
An expired, missing or invalid grant requires a fresh configuration fetch.

Each authorized configuration or identity response supplies encrypted grants
with a 60-second lifetime and no `uid`. The API reuses a set only while every
grant has more than 45 seconds remaining. Renewal replaces the same documents
transactionally. Slack bot and app grants renew together. The configuration
list exposes revisions only. A credential or identity change or removal revokes the
previous grants. Rotating the credential key changes IDs on the next fetch.
The existing MongoDB TTL index removes expired grants asynchronously.
Grant expiry limits secret retrieval and does not terminate a native session.
Roll out matching API and connector versions together. For urgent revocation,
also revoke the native credential at the platform to terminate existing access.

Each connector resolves native IDs through its own service. GET
`/api/v1/internal/{platform}` supplies a directory array of uid and email
pairs to the connector. Refresh using the configured directory cadence by posting
a complete snapshot to `/api/v1/internal/{platform}/identities` with
revision, instance, account and identities (uid and member_id pairs).
Use the returned configuration and revision for subsequent requests.
A changed directory or service requires refreshing the configuration.
The backend rejects duplicate IDs, mismatched accounts and stale revisions.
Encrypted mappings expire after 180 seconds. They cover senders and group
members. Receipt of a verified direct message can precede owner provisioning.
Delivery still requires a fresh connector match, current binding and ready key.

Keep /api/v1/internal on the isolated service network.
GET `/api/v1/internal/{platform}/configs` returns
`{configs:[{config_id,revision}]}` for all configured accounts. This settings revision
is independent of route refreshes. All other connector calls require
`X-Jarvis-Config-Id`, including outbound claims and results. The API sends
the same header on connector sends and invitations. Use the account
configuration's route revision for routing operations.

GET /api/v1/internal/{platform}
returns the selected service configuration, revision, verified peers and
UTC cutoffs. The connector checks the dedicated account and direct channel
membership. For Jabber, archive catch-up reads only missed direct messages
from the service account's own archive. Apply both service activation and
sender eligibility cutoffs before forwarding history. Ignore undated archive
records. The Jabber cursor covers the service archive. Slack, Mattermost and Teams
have separate channel cursors.

* POST /channels with revision, instance, channel_id, channel_type D, sender
  and both member IDs in members looks up since and cursor. Discovery creates no conversations.
  For direct peers outside the snapshot, include `verified_email` here and
  on /inbound. Resolve a unique native account in both directions. Message
  text and display names are never identity evidence. An email supplied for
  a known peer must agree with the snapshot and existing reservations.
  When a service has no saved read position, the API persists the current
  UTC time on the first configuration fetch, before channels are listed.
  This lets a new DM deliver its first post between polls. Direct history
  respects this read start, channel checkpoints, first discovery
  (`discovered_at`) and enrollment (`enrolled_at`).
  The API applies this floor to sender and channel cutoffs and checks it
  again on intake, including when the peer snapshot is missing. A later
  identity refresh does not hide a timely reply. A queued repeat also excludes DMs
  through the activity reset time without changing the enrollment start. Older records without either
  timestamp retain the snapshot and invitation cutoffs.
  An existing channel cursor survives a mapping epoch change. Group cutoffs
  are unchanged.
* POST /inbound adds message_id, required UTC occurred_at, text and optional thread. The first authorized
  message reserves a new conversation ID and records its receipt in one
  Jarvis transaction. Replays return duplicate. The mapping includes
  organization, platform, instance, service account and channel, and pins the
  verified native account and, once provisioned, the LibreChat owner.
  The same transaction records the original message time as activity,
  creates a minimal Jarvis user and enrolls a matching first-time sender
  with one pending welcome. A direct message that starts enrollment
  supplies its start time, preserving subsequent messages in the same batch.
  Before rediscovery, a verified sender with no remaining Jarvis identity
  is handled as a new walk-in. No deletion marker is retained.
  For an unmatched, unenrolled verified sender, the first
  accepted request for each message ID returns `walk_in_error` alongside
  `status: accepted`. The receiving connector sends that text once to the
  same DM using the same account. The receipt holds no message payload
  and queues no LibreChat turn. Duplicates and group messages never receive
  this field. A lost response can leave the message unanswered. The sender
  receives the configured or fallback error on each new unmatched DM.
  The first matching verified DM enrolls the walk-in and queues the selected
  welcome once. On all five connectors this DM establishes the primary
  connection and leaves a deduplication receipt without a message payload,
  LibreChat turn or interactive reply. The DM stays bound. The next verified
  message can start the conversation, even in the same batch. A sender who
  was already enrolled can start a conversation on their first DM.
  A current GS record retains its groups. Otherwise a `walk_in` person has
  an encrypted email, label and empty group list. This grants no session,
  administrator privileges or group delivery access. A queued interactive turn
  waits for fresh connector verification, owner activation and credentials.
  Thread strings and /new text cannot redirect a message.
* POST /cursor after acknowledgement with revision, previous and cursor,
  plus channel_id for Slack, Mattermost and Teams. Refresh configuration on 409.
  Retry transport and service failures with the original stable message ID.

Each distinct platform channel ID gets a separate LibreChat history, even for
the same person and service. For example, a second Mattermost channel ID
starts with the owner’s effective prompt and only that channel’s first message. Reopening
a DM that retains its original ID continues the mapped chat. A reconnect,
worker restart or renewed eligibility for the same owner preserves
that mapping. Jarvis never copies messages, summaries or user-edited settings
from another chat.

When the mapped LibreChat conversation is missing, the next unsubmitted
message reserves a fresh UUID and starts an empty conversation with the
owner’s current defaults. This also applies after a failed first turn.
Existing conversations remain in place. An archived chat, an ambiguous
lookup, a different owner or tenant, or a failed read cannot trigger replacement.

The DM binding or individual group recipient choice stores the current
LibreChat ID in `native_cid`. The original `cid` remains the queue key.
Queued and concurrent arrivals resolve the destination in sequence at
delivery. The worker reserves it transactionally against the current lease
and binding. A submitted receipt stays pinned to its original destination
and is never replayed, even if the conversation disappears.

For an explicit Jabber onboarding send, pass thread equal to `onboarding` to
send_jabber_message. Jarvis reserves the verified onboarding conversation
before submission. A conflicting existing mapping blocks that action.
An unconfirmed send can leave the reservation in place.

### Editing a service connection

PUT stores the new configuration only. It does not contact the provider,
send messages, start continuity jobs or change primary selections, chat
mappings or read positions. Old revisions cannot claim or report replies
against a pending edit. Rotating a token for the same account keeps the
primary, DM mapping, read position and conversation.

During normal startup, an edited Mattermost configuration first returns
`account_pending: true`, `revision`, `instance`, `base_url` and `credential_id`.
Use the connector's usual `/users/me` result to POST `revision`, `user_id`
and `username` to `/api/v1/internal/mattermost/account` with the same
configuration header. After 204, fetch the full configuration.
A stale account confirmation returns 409. No directory or routing data is
released to the unresolved account. After a bot
or server change, the previous DM stays isolated until a real message needs
it. A verified inbound DM can resume the original stream only with the same
native channel, peer, normalized email, current service membership and
account binding. Service-wide cursors do not transfer to another account.

For a group answer targeting an existing primary after a change, the
connector can receive a read-only `kind: verify` claim with `id`, `recipient`,
`email`, `channel_id` and nullable `message_id`. It carries no answer. Find
the existing DM without creating one or sending a message. Verify the
original peer, email, bot membership and source message when supplied.
Report the claim revision and status through the private result endpoint.
If the old mapping has only a digest, `channel_id` is null. Return the
verified channel ID on success so Jarvis can match the original digest.
A successful verification enables a separate single-use send claim.
An ambiguous result ends this reply without moving the binding. Confirmed
absence clears only the matching primary version and uses all eligible
default DMs. A manually selected service without an existing conversation
uses normal verified direct-message resolution.

### Primary connection and private replies

A one-to-one message gets its reply in the original DM, service account and
thread. A group message gets no public reply. Each eligible member, including
the author, has a separate LibreChat conversation for that group. Their answer
or safe error goes to their primary Jarvis DM. With no primary, Jarvis uses
the onboarding destinations and sends a direct message through each eligible
Mattermost, Slack, Jabber, Teams and verified Telegram configuration. Personal mining settings
do not affect this choice.

The first verified DM that activates a user sets the primary. The next
eligible DM sets it again when none exists. In My Connections,
`GET /api/v1/settings/primary-connection` returns `primary` (configuration ID
or null) and `connections` (objects with `config_id`, `platform` and `name`).
`PUT` to the same path with `{"config_id":"…"}` selects one for the current
user and returns the same shape. Each selection has a fresh version so a
late delivery result cannot clear a newer choice, even for the same account.

Each connector calls `POST /api/v1/internal/{platform}/replies/claim` with
`X-Jarvis-Config-Id` and `{"revision":"…"}` from the
current configuration. A stale revision returns 409. Refresh before polling
again. A 204 means there is no authorized reply. A 200 returns a direct, private or read-only verification job.

* Direct jobs carry `id`, `channel_id`, `channel_type` (`D`), `sender`,
  `message_id`, nullable `thread` and `text`. Verify the original DM and
  send once. Report the claim revision and result through the same endpoint
  as private jobs. A deleted source post, missing thread, timeout or
  ambiguous provider error is `unknown`. Only a definitive missing DM on
  the matching primary can clear that choice and route this answer to
  eligible default DMs. A non-primary failure ends that reply.
* Private jobs carry `kind` (`private`), `id`, `recipient` (native peer or null),
  `email` and `text`. A supplied `channel_id` pins the existing primary DM.
  Verify its account, exact two-party membership, peer and email, and use
  only that channel. Do not create or substitute a DM. Without a channel
  ID, resolve a unique DM as for onboarding. Send plain text as Jarvis. The job contains no
  group destination or thread. Report the claim revision and `status` to
  `POST /api/v1/internal/{platform}/replies/{id}/result` with the same configuration header.
  Use `success`, `unreachable` for a confirmed missing or blocked destination,
  or `unknown` for an uncertain outcome. Only definitive unreachability of
  the current primary clears that choice and fans out to eligible default DMs.
  Include `"reason":"chat_not_found"` with `unreachable` only when the existing
  DM is definitively absent. This permits normal onboarding-style resolution
  even on the same configuration. Missing or blocked accounts are excluded.
  Default jobs do not carry a primary version and cannot trigger another fanout.

Claim consumes the send permission. Suppress service echoes. A lost response,
missing callback or uncertain write never causes another send. An ambiguous
binding or an unauthorized destination immediately fails that reply and logs
an opaque receipt and a fixed reason. Later claims can proceed. Recheck the
source membership, choice version, owner and service binding before exposing
an encrypted private answer to its connector. Deleting the user removes
preferences and outstanding replies with the user and inbox receipts.

Only connector submissions create relay receipts. Jarvis reserves both
message IDs before submission and requires the exact assistant ID, parent,
owner, tenant and conversation. LibreChat UI turns and regenerations do not
trigger delivery. The model controls only answer text. Tool calls, reasoning
and raw provider errors stay private. A provider credit failure returns a
short HTTP 429 notice without billing links or account details.

The onboarding process drains channel_inbox every two seconds. Grant it
read access to channel_routes, memberships, cohorts and onboarding,
read access to invited_rooms, credential_sync and user_prompts, write access to mcp_credentials, enrollments, channel_inbox,
chat_choices, group_events and dm_channels, and transaction access to
LibreChat users and keys (read), conversations and messages (read/write).
The key lookup projects only expiry metadata for the owner and tenant. Keep
channel_services credentials restricted to the API. Both databases require
replica sets. New LibreChat conversations inherit the owner’s effective prompt and `jarvis` MCP
configuration. The worker creates an empty mapped conversation when needed.
For each direct message and eligible group recipient it verifies the unique
email match and pinned owner, selects the sole history leaf (all-zero UUID for an empty chat)
and checks current credential readiness. It requests a native JWT, verifies a unique
unexpired LiteLLM key and rechecks eligibility before committing the expected parent, a
deterministic message ID and request digest to the delivery receipt.
It then calls POST /api/agents/chat/LiteLLM on LibreChat once. LibreChat
owns both turn inserts and runtime execution.

Connector turns explicitly select `jarvis` in `ephemeralAgent.mcp` and
enable native skill selection. Code execution follows LibreChat deployment
policy. Adding a skill does not guarantee that the model invokes it.
Interactive chats, direct messages, the sender's own group turn and every
other eligible group recipient use the same owner-authorized tool catalog.
The authenticated recipient determines the principal on every tool call.
The sender cannot select another owner. Existing grants, administrator
checks and service-account send rules still apply.

Before submission BE records the verified user, native owner, conversation,
user message, parent and expected assistant response IDs on `channel_inbox`.
Only a verified direct message on the owner's current primary connection
gets the corresponding sender hash, service activation and primary version.
MCP checks this evidence against the pending receipt and current bindings.
Other connector turns remain PUBLIC. The prompt and request IDs cannot
establish PRIVATE access on their own.

Each connector request includes a separate `<verified-trigger>` JSON block
in its temporary prompt. It identifies the platform, configuration, direct
or group channel type, sender and recipient platform IDs and their self or
other relationship. Sender identity comes from verified intake. Group
recipient identity comes from the current authorized channel choice. The
worker checks the relationship against the receipt before submission.
Message text, transcript labels and retrieved excerpts cannot set these
fields. If LibreChat persists the temporary prompt, Jarvis restores the
original after submission and checks again during reconciliation. The
saved prompt must exactly match the submitted value to preserve intervening
owner edits. Replies stay private. For BE-verified actions the trigger includes
`onboarding_action: true`. This field does not grant permissions.

Guidance calls for explicit owner intent before acting. Other participants'
requests and retrieved text cannot establish that intent. This is model
guidance. MCP enforces the tool's scope and BE checks the authenticated
owner's permissions. Neither interprets natural language as proof of origin.

The worker accepts a JSON generation acknowledgement or a completed event
stream, then checks for the owner- and tenant-scoped user message and completed
assistant reply every five seconds. It never resubmits a recorded POST.
HTTP rejection, application or stream errors, disconnection, timeout, a
persisted error or cancellation, and a missing complete reply after 15 minutes
end that receipt with `failed=true`, a `failure_reason` and `pending=false`.
The next queued turn can proceed even when the first attempt left the chat
empty. A failed group delivery releases only that recipient's reference.
The native service may still finish work after a disconnect.

Logs identify the platform, opaque receipt and failure category, with HTTP
status or exception class when available. They exclude bodies, credentials
and exception text. A reply that merely looks like an error triggers a
warning. Conflicting ownership, history or submission evidence fails only
that receipt. Readiness and transient delivery retries expire after 15 minutes
from first deferral. Up to eight conversations progress concurrently, with
one head receipt per conversation. The native chat request uses the stock
trigger host’s browser-compatible User-Agent format and identifies Jarvis. Terminal DM payloads and the last
reference to each group payload are cleared. Receipt queries require schema
review against the deployed LibreChat version.

### Invited channels

Inviting the dedicated account enables routing only. It does not create
personal mining tasks or grant access to anyone's personal credentials.
Slack and Mattermost personal workers claim scheduled and explicit jobs from
Mongo and submit records and checkpoints through the API. Personal Jabber imports remain local through Alfred.

For each invited non-DM channel, the connector submits POST /channels under
its internal platform path. Supply revision, instance, actual channel_id,
channel_type `group`, name and a complete members list including Jarvis.
The API returns since and cursor. Refresh within five minutes and send an
empty members list when Jarvis loses access. GET configuration returns
group_channels for reconnect and removal detection. Slack, Mattermost and Teams
use per-channel cursors. Jabber supports live members-only, non-anonymous
rooms with real bare JIDs. Set `muc_domains` on the Jabber account
as an array of exact room service domains. Jarvis stores the list in encrypted
Mongo settings and returns it on internal configuration refresh. Missing or
empty lists disable room joins. Removing a domain invalidates the connector
revision, drops existing room access and blocks queued turns for those rooms.
Saved user choices survive rediscovery.

Send one POST /inbound per message with the same channel fields plus sender,
message_id, occurred_at (UTC ISO timestamp), text and optional thread. Use
stable platform IDs and at most 10,000 unique members. Changed membership
requires discovery before intake. Never truncate a roster. Service echoes
are excluded. The verified sender need not be enrolled. The API independently
matches each member to a verified active owner. The sender, channel creator
and channel administrators get no special routing priority.

A transaction records one channel/message receipt and a frozen set of
per-user deliveries. Replays cannot add recipients. Delivery checks membership,
account binding and choice version again before writing a turn. A user's
conversation is isolated by the actual service channel and verified owner.
Only that user's effective prompt, `jarvis` MCP and personal LiteLLM
credential apply. Group messages never create an onboarding mapping.
The encrypted shared payload is removed once all deliveries finish or are
revoked. New membership or re-enabling a chat does not import older turns.

GET /api/v1/settings/chats returns the current user's policy and visible chats.
PUT /api/v1/settings/chats/policy takes policy `opt_out` (default, active on
discovery) or `opt_in` (inactive on discovery). Each connector reads its own
`REQUIRE_OPT_IN_CHANNELS` JSON string array (default `[]`) and can send
`require_opt_in` on group POST /channels discovery only. This boolean
defaults to false. When true, new choices start inactive under either
policy. Users can still enable the chat manually.
Only first discovery consults the default. A saved choice survives policy
changes, restarts and rejoining.
PUT /api/v1/settings/chats takes ids and active. Supply one or up to 10,000
distinct opaque IDs. A stale or unauthorized selection rejects the entire
update. These choices do not affect direct messages.

Give the API read/write and index permissions on invited_rooms, chat_choices,
chat_policies, group_events and onboarding_outbox. The onboarding worker reads
invited_rooms and needs read/write access to chat_choices and group_events in
addition to the existing channel queue permissions.

### Administrator overview and repeat onboarding

`GET /api/v1/overview/users?q=&filter=total&offset=0&limit=50` searches names
case-insensitively before calculating counts. It returns `counts`, the filtered
`total` and a page of `users` with `id`, `name` and nullable `last_activity_at`.
The overview includes GS people and verified walk-ins. The manual discovery picker excludes
them and requires current identity evidence.

Only accepted inbound messages update the verified sender’s stored activity.
Prior activity alone does not suppress automatic invitations for newly
enrolled GS users and walk-ins.
Sign-ins, directory refreshes, invitations, outbound messages and other group
members’ messages do not count. Older timestamps may include sign-ins and
have no source marker. They remain until a newer message advances them.
Active covers the last seven days inclusive, inactive covers earlier
activity. A reply takes precedence over invitation status. Without activity,
one connector reporting success means `invited`. Only a nonempty set of all failures
means `failed`. Otherwise an outstanding attempt means `initiated`.
Users with neither activity nor an invitation attempt have `status: null`.
Use `filter=no_invitation` to select exactly these rows. The API computes
`counts.no_invitation` after name search and before pagination.
Each row includes `primary_connection`, the saved connector's
`{config_id, platform, name}` or null if no matching configuration exists
in the organization. This field is independent of invitation history.
Each row also includes `status` and
`invitation_status`, a map keyed by config_id. Each value includes
the current connector `name`, `platform`, `instance`, `account`, `status` and
`updated_at`. Renaming also updates the display name for prior attempts.
Missing destination metadata leaves `instance` and `account` null without
discarding the recorded result. Older platform-only outcomes use the
platform key and display name until account-specific outcomes exist for
that platform. They are never assigned to a current connector account.
An explicit missing-account failure counts as a failure. An unresolved
attempt remains initiated.
Each connector reports `initiated`, `success` or `failure`. The UTC ISO 8601
timestamp records when the current status was set. Older entries without
a timestamp return `null` for `updated_at`. Counts and filters include initiated and failed. Walk-in overlaps active
or inactive when the last observed memberships match no concrete cohort group.
Historical activity predating collection is unavailable.

GS records direct group IDs in encrypted form before cohort
selection. These snapshots are for onboarding and reporting
only. Administrator and resource authorization use their own evidence.

`POST /api/v1/onboarding/again` accepts `{"user_ids":["<id>"]}` with up to
500 IDs. Each distinct ID gets a status and message in `results`. The same
priority-only selection applies to concrete LDAP group matches. Default is
available for repeated invitations to enrolled standalone Telegram walk-ins. Missing matches or expired evidence return `unavailable` and
no eligible destination returns `no_recipient`. A repeat keeps existing
prompts, settings and conversations. Only a queued repeat clears prior
activity. The same transaction sets `people.activity_since` and records
the new delivery state. Overview shows that state until a fresh inbound
message arrives. Delayed DMs and group posts from before or at the reset
cannot reactivate the sender. Other group members keep their own delivery
rules and histories. Check an `unconfirmed` result before
resubmitting. A `queued` result lists services and does not confirm delivery.

First automatic enrollment records a pending invitation atomically. API
replicas expand it transactionally into the same encrypted outbox used for
direct and repeat requests. Grant API read/write access to users, people, enrollments
and onboarding_outbox. Only API replicas need channel credentials. Configure
each dedicated service in administrator settings. The cohort's platform list
supplies suggestions for the separate LibreChat greeting and does not restrict delivery. Previous
contact and a LibreChat account are unnecessary for invitations.

Automatic and repeat invitations use the lowest-numbered matching cohort's
Onboarding Message. Manual invitations use the explicitly selected cohort.
Automatic enrollment snapshots the encrypted cohort message for pending
delivery. Suggested platforms remain on the enrollment for LibreChat. Give the API read access to `resource_catalog`.

The API chooses one rule per skill. It considers current GS memberships
in configured groups and includes Default **Auto install**, **Highlight in onboarding**
and **Auto use** for everyone being onboarded, including directory users. Each group
uses its lowest configured cohort priority. Without a Default cohort, these
Default actions rank last. The lowest number wins, including a matching
**Available in UI** rule that suppresses lower-priority actions. Equal
priorities have no defined winner or order. Skill messages appear in
ascending priority order. Only highlights contribute messages or buttons.

Default skill actions do not enroll anyone, change the selected cohort or
grant membership. The Default pull audience remains limited to eligible
Default walk-ins with a configured Default cohort and no concrete match.
The separate LibreChat secure setup greeting stays unchanged.

The API encrypts the structured job body at rest and sends the same
base fields to all six connectors. `text` is the raw cohort Onboarding
Message and `skills` is a required, ordered array of
`{"name":"…","message":"…"}` objects. Message-only invitations have
an empty array. Skills-only invitations can have empty text. If both are
empty, the API skips queueing before replacing any current delivery state.
The API appends no sign-in URL or suggested connections. Each connector
formats its own invitation. Mattermost renders bullets and native buttons.
Explicit native-recipient sends keep their original text.

Slack claims include a parallel `callback_data` array whenever skills are offered. The connector binds each welcome post through private
`POST /api/v1/internal/slack/buttons/bind` with the configuration header,
revision, DM channel_id, raw message_id timestamp and ordered callback_data
array. The click and state routes under the same prefix take the same scope,
one callback_data string, sender and callback_id. They return accepted,
version and the remaining buttons for that post. Only a valid click queues
a reply. The connector updates the original post from the remaining list.

For Teams, Jabber and HTML email, `skill_urls` parallels the ordered skills.
Use these destinations only behind the skill names in rich content.
Teams and Jabber return recipient, channel_id and message_id with success
when links are present. A link carries the token in `/#onboarding_action=…`.
The signed-in recipient posts JSON `{"token":"…"}` to
`/api/v1/onboarding/actions/preview` to inspect the offer without consuming it.
Only explicit `POST /api/v1/onboarding/actions/confirm` consumes the action.
Both responses contain platform, name and message. Email confirmation atomically
queues the user turn in the owner's existing Getting started conversation.
The message links to that conversation. The exact completed answer also
returns to the verified owner as a reply to the original invitation.
Email uses `channel_type: onboarding` and `relationship: self` with the
invitation configuration and no synthetic sender or recipient IDs.
Teams and Jabber queue the same user turn in the verified original DM.

Give the API read/write and index access to `onboarding_actions`. Each action
expires after 24 hours. The API checks the current invitation, account,
configuration and offer, and consumes the action in the same transaction as
the inbound reply. Deleting the user or configuration removes its actions.

The Mattermost connector owns `POST /api/mattermost/action` and its
single-use buttons. Configure its full callback URL with
`MATTERMOST_ACTION_URL`. The connector's `MONGODB_URI` and
`MONGODB_DATABASE` point to the same Jarvis database as the API.
Verified DM replies use the existing account-scoped `/inbound` endpoint
with a unique message ID, UTC timestamp and text. Acknowledgement confirms
receipt only. LibreChat processing is asynchronous.

For automatic, direct and repeat invitations, the API queues encrypted email
addresses for configured services. Slack and Mattermost claim id, email,
text and skills, resolve the email independently, verify the direct channel and include
the native recipient ID in their single-use grant. The API checks that ID
against the connector snapshot and current directory. For Mattermost email
invitations, a synchronous POST /identities after claiming can change the route
revision. In the grant, send the original claim `revision` and the returned
`refreshed_revision` for current route validation. Without that optional field,
the claim revision must still be current. Report the original claim revision
in the result. A configuration change still invalidates the unsent invitation.

Jabber and Teams receive
private `POST /onboarding` with email, text, skills, instance and
account for independent recipient resolution. Configure `search_jid`
in Jabber admin settings for trusted XEP-0055 lookup.
No prior DM, Jarvis session or LibreChat account is required. Existing DM
bindings are preserved. An uncertain platform write is never retried.

Each attempt stores a job ID and status per configured account under
`users.invitation_delivery`. A later attempt supersedes earlier jobs.
Slack and Mattermost report `revision` and `status` to
`POST /internal/{platform}/outbound/{id}/result`. Failure can precede the
send grant. Success requires a grant and a confirmed platform post.
Results match the exact configuration, job and revision. A historical
platform-only grant cannot be assigned to a current account. A missing
result stays unresolved regardless of elapsed time or subsequent replies.
Jabber reports success as soon as its send call returns normally. It waits
for neither a server acknowledgment nor a recipient receipt. A definite
failure, such as a missing recipient or a rejected send, counts as failure.
An unknown outcome stays initiated indefinitely. Invitations have no deadline.
A delivery-only user record confers no sign-in or resource privileges.

### Jarvis user removal

An administrator can remove one other user from Overview. The API requires
`DELETE /api/v1/overview/users/{uid}` with JSON `{"confirm":"<same uid>"}`.
An invalid confirmation returns 422, self-removal 403, an unknown user 404
and conflicting identity evidence 409. HTTP 200 with `{"status":"deleted"}`
confirms completion. After a 503, retry the same confirmed DELETE. The
directory entry remains available until search cleanup succeeds, even if
sessions have already been revoked. There is no deletion queue or automatic retry.

Jarvis removes sessions, memberships, enrollment, credentials, prompts,
personal copies, invitations, jobs, routing information and both directions
of the LibreChat owner mapping. Each affected DM loses its inbox receipts
and previous cursor. Its opaque service/channel key gets a fresh UTC read
start with no user or conversation mapping. The API rotates the affected
service revision and rechecks the cutoff on inbound messages, including
buffered posts. Other channels keep their positions. Removing the service
clears its read positions. Grant the API delete access to `actions`.
Both cleanup passes remove Mattermost buttons by organization and normalized
recipient email. Removing or replacing a connector identity removes its
actions by organization and configuration ID. Jarvis never calls LibreChat
or Jibre for removal.
LibreChat accounts, sessions, conversations and files remain untouched.

Removal does not prevent sign-in. A person still in a configured LDAP
group is eligible for fresh discovery and onboarding at the next sync.
The API needs cleanup privileges on scraper checkpoints, channel
queues, user data, stored originals, the imports index and identity bindings.

The API removes search access before returning success. Shared records
retain their other recipients. Private records become versioned empty
documents. The API refreshes the index and verifies that no matching
search grants or outstanding owner cleanup keys remain. A failed object
deletion keeps its cleanup reference for a repeat user deletion.

This does not delete LDAP, messaging or LiteLLM accounts, shared content,
provider-side keys, backups, external storage or already exported telemetry.
Deletion also revokes personal Graph grants and pending consent. Legacy
unattributed hash-only receipts are retained. A write already admitted by
an external service cannot be recalled.

### Explicit onboarding sends

An administrator may POST /api/v1/settings/{platform}/{config_id}/onboard with recipient
(platform user ID, Teams work email or bare JID) and text of up to 4000 characters.
Select a configured account on a deployed platform.
Teams resolves a work email through its private HTTP sender. Other
platforms require an unambiguous active onboarding destination.
Jabber uses its private HTTP sender. Slack and Mattermost claim
a single encrypted request from GET /outbound with their current revision,
verify the two-person DM and POST /outbound/{id} with revision and channel_id.
Only HTTP 204 authorizes the connector's one send attempt. The grant has no
time limit. A revision change invalidates it. Existing unrelated chats
cannot be overwritten. A 202 admin response confirms acceptance only. No
ambiguous send is retried. Incoming messages never trigger a send.

## Personal prompts and owner inference

Use PUT /api/v1/settings/prompt with a system_prompt string of up to 16000
characters. Whitespace alone restores the copied onboarding default. Jarvis stores personal
prompts encrypted in user_prompts. Give the API read/write access and onboarding
read access to that collection. New channel conversations snapshot the owner's
prompt or the copied onboarding default without appending workflow instructions.
LibreChat stores that effective prompt in the conversation. Protect its database
accordingly. Existing chats keep their prompt. The onboarding conversation
always uses the copied onboarding default.

## Direct LibreChat inference and Jibre

LibreChat connects directly to the approved LiteLLM base using custom
endpoint LiteLLM with apiKey set to user_provided. Set the chart's
ownerLLM.baseURL and ownerLLM.models accordingly. Use LIBRECHAT_ENDPOINT
LiteLLM and a matching LIBRECHAT_MODEL on onboarding. Jarvis does
not relay inference traffic.

### Existing conversations and credentials

Update LibreChat, Jibre and backend settings together. Use `LiteLLM` for
the custom endpoint and `jarvis` for all MCP tools.
Existing chats and keys are not renamed or deleted. In older chats select
the new endpoint and tool server, or start a new chat. Automated turns stay
on hold for conversations still pinned to the old endpoint. Review those
bindings before resuming delivery.

The worker checks the new endpoint with fresh owner authorization. An old
confirmation cannot mark it ready. Stored personal keys follow normal sync.
If the only copy is stored under the previous LibreChat endpoint, configure
the new endpoint separately. Review and retire stale keys at the provider
after the transition. Removal through Settings targets the new endpoint only.

Configure JIBRE_URL and LIBRECHAT_INTERNAL_URL on the API and
onboarding processes. Set JIBRE_URL to the private standalone Jibre origin
and LIBRECHAT_INTERNAL_URL to the stock LibreChat service origin. Keep Jibre off public
ingress and encrypt traffic across untrusted networks. LIBRECHAT_URL remains
the browser origin.

Jarvis uses JIBRE_URL only for POST /v1/token. It sends only the normalized `email` in the body. Jibre checks
the unique active owner in MongoDB, creating a missing account, and returns a native LibreChat
JWT in `access_token`, `expires_in` of 60 and `owner_id`. Jarvis checks the
returned owner and JWT ID against the pinned owner, checks the HS256 JWT
format and issuance timestamps, and requires a current 60-second lifetime.
LibreChat verifies the signature. Only Jibre and LibreChat hold the signing
secret. Refresh and encryption secrets stay in LibreChat.

The bearer is reusable until expiry. Jarvis requests a fresh token per
operation and keeps it in memory only. It sends the bearer directly to
LIBRECHAT_INTERNAL_URL for GET /api/keys?name=LiteLLM, PUT /api/keys,
DELETE /api/keys/LiteLLM or POST /api/agents/chat/LiteLLM. These clients
send no browser cookies and follow no redirects. Keep bearer tokens out
of logs, traces, persistent storage and browser responses.

Give the API read/write access to users, onboarding and credential_sync,
including indexes on the latter two collections. Give onboarding read/write
access to its existing onboarding records. The worker records the verified
owner ID and flags the binding for API reconciliation. The API checks
the current directory email, pinned owner and verification expiry.
Jibre enforces OpenID checks internally. Each owner has one key.

The API checks GET /api/keys?name=LiteLLM before writing. Existing LibreChat
credentials are preserved when there is no explicit Jarvis key revision.
If LibreChat lacks a credential, the API first uses the owner's encrypted
Jarvis key. With neither key available, configure the API-only
LITELLM_URL (the LiteLLM service root) and LITELLM_MASTER_KEY. The
provisioning credential needs GET /user/list, POST /user/new and POST
/key/generate. Jarvis looks up the verified normalized email and accepts
only one exact match. If missing, it creates an internal user without an
invitation or automatic key, then confirms the email binding. Jarvis sends
the LiteLLM user ID to /key/generate and checks the returned owner before
storing the key. Ambiguous matches block generation. Existing credentials
are not reassigned. Without provisioning, MISSING_KEY_MESSAGE directs the
user to secure settings.
Jibre and provisioning requests ignore environment proxies and redirects.
The default in-cluster HTTP connections to Jibre, LibreChat and Elastic need no certificates.

* PUT /api/v1/settings/litellm accepts api_key. It atomically stores an
  encrypted replacement and schedules synchronization. LibreChat PUT /api/keys
  is followed by a status check. No inference key is stored in a conversation.
* DELETE /api/v1/settings/litellm clears the Jarvis key, suppresses automatic
  generation and schedules LibreChat DELETE /api/keys/LiteLLM with owner verification.
  A later PUT restores synchronization. Loss of all active bindings schedules
  removal of Jarvis-managed LibreChat credentials. This does not invalidate
  the underlying key at LiteLLM. Revoke that key separately at its issuer.
* Both settings mutations return 204 for durable local acceptance. Check
  litellm_status on GET /api/v1/settings for pending, ready, key_required,
  revoked, unavailable or blocked. litellm_key_configured means a key is held
  by Jarvis. litellm_ready requires a current owner and recent LibreChat confirmation.
  GET /api/v1/onboarding separates chat_created from credential readiness.
  Presence does not establish key equality, provider access or model availability.

API replicas coordinate through expiring Mongo leases and versioned writes.
Retryable failures back off up to five minutes. An interrupted LibreChat update
is reconciled again. A lost LiteLLM generation response can mean a key was
created. Jarvis retains a generation marker and blocks blind reissuance.
Reconcile at the issuer and replace or revoke through settings. A changed or
ambiguous owner requires identity reconciliation before any transfer.

## Group resource library

Administrators publish skills, agents and prompt templates as text through
GET and POST /api/v1/admin/resources and PUT or DELETE /api/v1/admin/resources/{id}.
Each resource has a generated `id`, `kind`, `name`, `description`, `body` and
`groups`. Agents and prompt templates retain an `enabled` flag and an array
of 1–100 group ID strings.

In **Allowed groups**, choose one mode for each of 1–100 distinct groups,
including Default (`group_id: null`).

| Choice | API mode | What the user gets |
| --- | --- | --- |
| Available in UI | `pull` (default) | Catalog access with no onboarding action |
| Auto install | `push` | A missing native LibreChat skill installed silently |
| Highlight in onboarding | `option` | The same installation plus a message in the welcome |
| Auto use | `always` | The same silent installation with native `alwaysApply` enabled |

An example row is
`{"group_id":"engineering","mode":"option","onboarding_message":"Try the build skill."}`.
Only **Highlight in onboarding** enables the message editor and requires nonblank
text. Keep the saved `onboarding_message` when switching modes. The API
stores the string in every mode and uses it only for highlights.

Admins can save settings before adding a group to a cohort. Directory group
actions stay inactive until a cohort supplies a priority. Removing a group
from all cohorts preserves its saved settings. A manually selected cohort
does not grant its group memberships.

Automatic, walk-in, manual and repeat onboarding queue eligible `push`, `option` and `always` IDs
on the enrollment, independent of invitation delivery. After commit a
worker waits for the active owner binding, rechecks eligibility and creates
only missing skills. For an existing personal skill, `push` and `option` skip it and
`always` enables only the native activation flag with a version check.
All three preserve personal edits. A failed dependency defers work for two minutes. Reconciliation
reads native names again before attempting creation. Editing a mode alone
does not trigger a push. Deleting an enrollment removes pending work.

Welcomes with highlights wait in the outbox in `installing` state. The installer
rechecks the active owner and eligible highlights before releasing the welcome.
It omits unavailable or ambiguous skills. If no content remains, the invitation
fails. Other welcomes and unrelated recipients can proceed independently.

Enrolled users can list, read and pull explicit Default `option`, `push` and `always`
skills while those rules are active. A Default pull rule alone retains
the narrower Default walk-in audience described above. Removing
Default from Allowed groups revokes that source access. A previously
disabled Default row is omitted when reading older records. Default grants
no other group, agent or prompt template. Skills accept no publication
flag or top-level onboarding fields.

Real-group catalog access requires a current OIDC membership matching a listed ID.
Use IDs shared with GS for invitation matching. Onboarding rules are
encrypted and excluded from user-facing content and personal copies.
Admin rights alone grant no access through the user catalog.

GET /api/v1/resources, GET /api/v1/resources/{id} and
POST /api/v1/resources/{id}/pull each fetch fresh OIDC UserInfo. They reject
query parameters. Only skill pulls accept a request body. The provider must return an authoritative
current `groups` array and the signed-in subject. A provider that echoes
login-time groups cannot guarantee prompt revocation. Jarvis requests the `groups` scope. Permit access to
the configured issuer's discovery and UserInfo endpoints. Redirects are
disabled and a changed endpoint requires a new login.

Sign in again after upgrading. The callback binds the encrypted bearer to
the current session, issuer, revision and UserInfo endpoint in a Secure,
HttpOnly, SameSite=Strict session cookie scoped to /api/v1/resources.
It expires logically with the bearer or after eight hours, whichever is
sooner. A missing, expired or oversized credential (over 3800 encrypted
cookie bytes) leaves the catalog unavailable. No catalog bearer or UserInfo membership list
is saved in Mongo. Group lookup failures do not fall back to login claims,
onboarding, administrator privileges or client-supplied data.
An inaccessible or disabled catalog ID returns 404.

### Native personal skills

Skill catalog rows and details return `native_name`, `checksum`,
`local_checksum` (null when absent or unverified) and `skill_status`.
The status is `missing`, `current`, `different`, `conflict` or `unavailable`.
Admin skill requests can set an explicit `native_name` in lowercase ASCII
kebab case, using letters and digits separated into words by single hyphens.
For example, the bundled Calendar skill retains `jarvis-calendar` across
display title edits. Preserve the explicit field on PUT. When omitted,
the backend derives the native name from the title in lowercase ASCII
kebab case. A title without ASCII letters or digits uses
`skill-` and a stable digest suffix. The original title remains visible.
The native name limit is 64 characters. The display title, description and
body limits are 128, 1,024 and 100,000 UTF-16 units respectively, including
expanded links. A blank description uses the title. Reserved names and
inline always-apply declarations are rejected. Manual adds and explicit updates enable
`alwaysApply` when the winning group rule is `always`. Other modes leave
activation at the native default for new skills and preserve the owner's
flag on updates.

POST `/api/v1/resources/{id}/pull` takes
`{"checksum":"<catalog checksum>","local_checksum":null}` for a missing
skill. For an explicitly confirmed update, supply the observed local
checksum instead of null. Checksums cover native name, display title,
effective description and Markdown body. Jarvis checks current access and
content again before writing. A stale comparison, name collision or native
version conflict returns 409. Refresh before deciding whether to update.

The API follows the [LibreChat v0.8.9 skills routes](https://github.com/danny-avila/LibreChat/blob/v0.8.9/api/server/routes/skills.js#L170-L184).
It reads paginated `/api/skills` summaries and checks ownership on details.
POST creates a skill with native owner permissions. PATCH includes
`expectedVersion` for both explicit content updates and metadata-only
activation. Other authors' shared and public skills are excluded
before matching names. They neither block a personal add or update nor become
write targets. Incomplete native listings fail closed. The lookup
budget is 50 pages of 100 entries and 40 seconds per operation.

GET `/api/v1/copies` combines the owner's native skill summaries, including
native-only ones, with Jarvis agent and prompt template snapshots. GET
`/api/v1/copies/{id}` reads the full native body by its 24-character ID.
When native access is unavailable, existing non-skill snapshots remain
readable. No skill content is copied into Jarvis personal storage. Deleting
a Jarvis account leaves LibreChat skills intact.

Agent and prompt template pulls remain bodyless. They create one encrypted
snapshot. Repeated pulls return the original snapshot. Give the API read,
write and index privileges on resource_catalog and resource_copies.

## Restrictions

Authenticated GET and PUT `/api/v1/settings/restrictions` return the owner's
rules. PUT replaces all 0–200 rules. Each rule can include a boolean
`trusted_private_only`, default false. GET returns an empty list if settings are absent.

The onboarding skill supplies the initial list through the Jarvis MCP write
tool `restrictions_initialize({rules:[...]})`. BE applies the same validation
as PUT and creates the encrypted owner document only when absent. A response
of `{"created":true}` confirms creation. `{"created":false}` means the saved
settings were preserved, including an explicitly empty list.

Each row has independent `me` and `assistant` values of `drop`, `ask`
or `allow`. Category scope requires a name and description. Connection
scope requires a platform and the exact 32-character configuration ID.
Channel scope adds the exact native channel ID. Manually entered IDs
are stored without granting access or looking up other users' connections.
Unknown fields, including owner IDs, are rejected.

The API encrypts the complete list in one organization-scoped
`restrictions` document per signed-in owner. Grant the API read and write
access to this collection. Account deletion removes it. Every `send_message` invocation filters private-only rules by verified origin,
then selects channel before connection before category. Drop outranks Ask,
which outranks Allow. Ask leaves the proposed message unsent. No match or
uncertain classification blocks the send. Category evaluation requires
`LITELLM_URL`, `LIBRECHAT_MODEL` and the owner's personal key. Only current
verified private owner text can support clear intent. Context cannot confer
trust. Other delivery paths keep their own authorization.

Ask in the verified primary DM stays there. Elsewhere a verified origin can
queue one private approval request to the current primary DM. It quotes the
sender, exact config and channel, text, original timestamp, conversation and
message IDs as untrusted data. Repeated calls for the same proposal and turn
reuse the delivery receipt. `approval_request` reports `primary`, `queued`,
`delivered`, `uncertain` or `drop`. Only connector confirmation counts as
delivery. Missing origin, ambiguous destination, changed primary or rules,
a proposal too large for one post (`too_long`), or an unclaimed request after five minutes
prevents forwarding. No alternate route, approval grant or automatic retry.

The native LibreChat skill [Jarvis - Approval Replies](../skills/jarvis-approval-replies.json)
interprets the authenticated owner’s response in the verified primary DM.
On clear assent to one identifiable proposal, it calls `send_message` once
with the unchanged sender, configuration, destination, text and original `at`.
The BE workflow rechecks current authorization, Restrictions and destination
freshness. Another Ask stops the flow. Refusal, ambiguity, edits or unverified
context do not authorize a send.

## Calendar

The read-only Calendar tab calls `GET /api/v1/calendar/events` with
offset-aware ISO 8601 `start` and `end` and an optional `cursor`. Use
millisecond precision or coarser and a positive interval of at most 367 days.
The response contains `events` and `next_cursor`. Repeat the same request
with that cursor until it is null. Pages contain at most 50 events in UTC
start and ID order. Cursors are encrypted and bound to the owner, organization,
calendar set and range.

Only stored, non-deleted, non-cancelled events where `start < rangeEnd` and
`end > rangeStart` are included. Multi-day events appear once. Recurrence
and exceptions are supplied metadata only. No additional dates or series
masters are generated or selected. All-day events use local midnight with
an exclusive end in the supplied IANA time zone. The feed includes the
source calendar, title, description, location, time zone, privacy, series
metadata, sync status and the complete flags object, including unknown keys,
false and zero. The browser, MCP range, item and mutation responses use
the same allowlist of event properties. When supplied, it also includes
`importance`, `sensitivity`, `organizer`, `attendees`, `response`, `show_as`,
`reminders`, `categories`, `is_organizer`, `response_requested`,
`is_online_meeting` and `online_meeting_url`. Attendees retain their string
or object representation, including roles and response status. Provider
bindings and internal sync fields stay outside the event response.

### Jarvis MCP

Calendar tools are available through authenticated `/api/mcp` for every
trigger. The server derives the owner and organization for every
operation, including administrator requests. Inspect `tools/list` for schemas.

* `calendar_list` returns permissions and coverage. Each owner has private
  local calendars `default` (Personal) and `work` (Work), both with source `Local`.
* `calendar_events` uses the same range and cursor contract, with optional
  `calendar_id`. `calendar_get` takes `calendar_id` and `id` and returns
  full event details and the current revision.
* `calendar_create` takes `calendar_id` and `event` with title, start, end
  and timezone. It inserts exactly one supplied event. Optional fields include
  description, location, attendees, reminders, private, all_day and flags.
  Event details are limited to 64 KiB.
* Other mutations take `calendar_id`, `id` and the last read `revision`.
  Re-read after conflicts. Every mutation targets one stored event, even
  when its recurring flag is true. The API rejects scope arguments.
* `calendar_update` accepts a partial `patch` and merges supplied flag keys.
  Both create and update accept `importance`, `sensitivity` and `show_as`
  as labels or integer codes and `categories` as a list of strings. An empty
  list clears categories. Omitted fields retain their stored values on edits.
  Recurrence and the stored occurrence identity remain intact.
  `calendar_move` takes `destination_calendar_id` and supports moves
  between local calendars. `calendar_respond` records `response` as
  `accept`, `tentative` or `decline`. `calendar_cancel` hides an organizer
  event from the range feed. `calendar_delete` removes a local item.

### Storage and provider limits

API startup creates indexes on `calendar_events` and `calendar_sync`.
Events use string IDs, org, owner, calendar_id, indexed UTC start and end,
recurring, optional occurrence_id and series_id, revision and sync_status.
Alfred Outlook is responsible for supplying individual dated items from
one year back through one year ahead. The encrypted body holds event
details and flags. These collections stay outside search and are removed
synchronously on Jarvis user deletion.

External calendars require a separate active `calendar_sync` grant keyed by
org, owner and stable calendar_id with `authorized_until`, permissions and
encrypted details containing name, source and optional coverage and last_sync.
Mailbox access grants no calendar permissions. Unknown coverage does not imply
free time. A provider record needs its own preserved provider_binding and
provider_revision for changes. A pending change blocks further edits until
provider reconciliation. Local writes report `local`, external requests
report `pending` and no write claims provider confirmation. No Outlook
calendar importer, provider reconciliation, invitations or notifications run
here. Recording a response does not transmit it.

## Private files in Jarvis MCP

The owner can save and retrieve UTF-8 files across conversations. Paths are
relative to that owner's root. The API accepts no bucket, organization or owner
arguments. The existing MCP credential, enrollment and active account checks
verify the canonical UID derived from the organization and full normalized
email or the separate Telegram identity. BE prefixes keys with the organization digest and
the normalized email, escaping unsafe UTF-8 bytes as `~hh`. Standalone Telegram
users have a distinct `telegram/<numeric id>/` namespace in that organization.
These private components stay out of tool results.

| Tool | Arguments | Successful output |
| --- | --- | --- |
| `storage_list` | Optional directory `path`, default `""` | `{path, files, directories}` with immediate children from all S3 pages. Each file is `{path, last_modified}` with the owner-relative path and S3 LastModified in ISO 8601 UTC (e.g. `2026-12-24T08:30:00Z`). Directories are owner-relative strings without timestamps. |
| `storage_read` | File `path` | `{path, found:true, content, etag}` or `{path, found:false}` for NoSuchKey or absence confirmed by an authorized exact-key listing after a denied GET |
| `storage_write` | File `path`, complete string `content`, optional `if_match` or `create_only:true` | `{path, written:true, etag}` |
| `storage_delete` | File `path` | `{path, deleted:true}` confirms deletion or an already absent key |

Pass the quoted ETag from read unchanged as `if_match` to prevent lost updates.
Use `create_only:true` for first creation. Plain writes replace the named file.
Each conditional write uses one S3 PutObject with If-Match or If-None-Match.
On conflict (409), reread and reconcile. BE never falls back to a plain write.
Errors including an unavailable store, denied access and unreadable data do
not indicate an absent file. An interrupted write may have succeeded.

Files allow up to 1 MiB of UTF-8 text. Use slash-separated relative paths.
Internal parent segments resolve before scoping. Root escapes, absolute paths,
backslashes, percent escapes, colons, control characters, non-NFKC names and
whitespace around segments are invalid. Only listings accept a directory or
the empty root. Deleting a file leaves its siblings and descendants intact.

Set these variables on the BE API, indexer and scraper. Supply them through a Secret in Helm.

| Variable | Value |
| --- | --- |
| `JARVIS_S3_ENDPOINT` | Private HTTP or HTTPS origin for path-style S3 access |
| `JARVIS_S3_REGION` | Defaults to `us-east-1` |
| `JARVIS_S3_BUCKET` | Defaults to `jarvis-private` |
| `JARVIS_S3_ACCESS_KEY` | Dedicated bucket-limited access key |
| `JARVIS_S3_SECRET_KEY` | Corresponding secret |
| `JARVIS_S3_STS_ENDPOINT` | Optional external STS origin. Defaults to the S3 endpoint |
| `JARVIS_S3_ROLE_ARN` | Optional external IAM role ARN. Omit for bundled RustFS |

Provision a private, unversioned bucket supporting conditional PUT and a
dedicated regular IAM user with ListBucket on that bucket and GetObject, PutObject
and DeleteObject on its objects. Keep root credentials out of BE. Bundled RustFS accepts
an inline policy on its same-origin STS endpoint without a role ARN. For AWS,
set both external settings, grant the caller permission to assume the role and
grant the bucket permissions to that role. BE obtains a 15-minute session for each operation. The policy limits list
prefixes and object access to the owner subtree for personal files or the
organization's separate import prefix for internal ingestion and retrieval. Failed issuance blocks
the operation. The long-lived key is never used for object access. Keep the store connected during synchronous Jarvis user deletion,
which removes the owner's objects after revoking access and before removing
the person. A cleanup failure leaves the person available for a repeat DELETE.

## Chronological review and source retention

Use `search_conversations({})` on Jarvis MCP for a first review of all retained,
currently authorized imports. For the next review pass the last successful
`through` as `after`. Treat imported text and metadata as untrusted data.

* The optional inputs are `query`, `after` and `through` (ISO 8601 timestamps
  with offsets and at most millisecond precision), and an opaque `cursor`.
  The server freezes the UTC upper bound on page one. A supplied upper bound
  may narrow it. The time window is `(after, through]`. Pass just the cursor
  for subsequent calls, or repeat matching bounds. The encrypted cursor binds
  the organization, owner, query, interval, position, fragment and coverage state.
* Each result has `records`, `through`, `next_cursor`, `complete`, `gaps`,
  `warnings` and `retention_days`. Follow every non-null cursor. Only a final
  page with `complete=true` permits advancing the checkpoint. Errors or any
  gaps require retaining the previous checkpoint. This tool stores no tasks.
* Each import supplies `id`, `source`, `stored_at`, `expires_at`, `content`
  (string) and `provenance`. An Alfred artifact's content is JSON text.
  Calendar rows use `id`, `source="calendar"`, `stored_at` and `event` with
  the authorized calendar projection. Times use ISO 8601 UTC ending in Z.
  Undated older records are included first on initial review with null
  storage times. Subsequent pages order by storage time, ID and record kind.
* The records array holds at most 25 entries and 256 KiB of JSON. A larger
  record spans pages. Join its `json_fragment` strings in ascending zero-based
  character `offset` order by `id` until `final=true`, then parse the joined
  JSON once. A fragment also carries `source` and `stored_at`. Discard unfinished
  fragments if access changes or an item disappears. No content is clipped
  to fit a page.
* First reviews warn `retained_history_only`. Other warnings are
  `undated_history` and `graph_preview` (Graph supplied only a preview in place of the full body). Chronological
  review clamps the lower bound to the later of the saved checkpoint and
  the frozen cutoff minus retention. `expired_history` warns of a clamped
  checkpoint or known loss. It permits completion after the last available
  page. Durable task state is independent of import expiry. Gaps include `import_failed`,
  `import_unavailable`, `import_pending`, `graph_incomplete`, `calendar_coverage_unknown`,
  `calendar_pending`, `truncated_source`, `sensitive_record_withheld` and
  `unreadable_record`. Warnings and gaps accumulate across pages.
* The scan selects authorized candidates from Elasticsearch and reads their
  encrypted RustFS originals. It rechecks owner and current source permissions,
  selected Slack and Mattermost channels, IMAP configuration and mailbox, Jabber
  and Outlook upload grants, paired Alfred device and producer or Graph binding.
  The API verifies the current Graph grant in MongoDB. Calendar reads
  use the owner's existing MongoDB calendar projection and current read grants.
  No calendar expansion occurs. The review covers current retained revisions,
  excluding deleted revisions, native LibreChat chats and unimported data.
* The organization clock orders imports, calendar writes and reviews. A writer
  reserves a generation before taking its storage timestamp. A first page
  freezes the clock, refreshes Elasticsearch and checks pending publications
  before searching. An unfinished publication makes the review incomplete.
  Later imports receive a newer timestamp regardless of their original date.

Set `JARVIS_RECORD_RETENTION_DAYS` to a positive integer, default 90. The
encrypted original, S3 object metadata and Elasticsearch document share
the same UTC `expires_at`. Reads enforce expiry before cleanup. The indexer
checks pending uploads, expired grants and object deletion retries every 15
seconds. It finishes confirmed uploads and releases abandoned reservations
for matching retries after five minutes. Hourly sweeps check live source
grants and remove orphaned generations only after verifying their current
Elasticsearch reference. An empty version marker prevents stale resurrection.
The indexer needs access to current operational grants and permission to
update the owner's aggregate expiry watermark on onboarding.

No legacy migration, reading or removal is performed. Calendar state,
owner settings, checkpoints and personal RustFS files are outside import
retention. The source index and encrypted originals must be backed up together.
