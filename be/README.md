# Jarvis backend

## Compose development

Compose uses the `development` target for the API, indexer, scraper and
onboarding worker. It mounts `./be/jarvis` at `/app/jarvis` and
`./common/src` at `/app/common-src`, both read-only. The development
entrypoint watches both packages and restarts each running role on Python
changes. Polling supports Docker Desktop mounts. The mounted Common package
takes precedence over the installed copy.

Rebuild and recreate the development containers once when switching from
the previous image, and after dependency, Dockerfile or entrypoint changes.
Ordinary Python edits need no rebuild. For a standalone development image,
build with `--target development` and supply both mounts when running it.

## Release image

Build from the repository root with
`docker buildx build --target production --build-context common=./common -f be/Dockerfile ./be`.
The default final stage copies the backend code and includes the installed
Common package. It has no reload entrypoint or source mount requirement.
CI publishes the BE image under its next patch version and pins that exact
tag in the BE Helm subchart for all four roles. Keep release tags immutable
in the registry.
The named context supplies `jarvis-common`. For local development install
`./common` alongside `-r be/requirements.txt` in the same environment.
The shared package owns Jarvis MongoDB document types, BSON encryption
helpers and indexes. The backend owns connections, encryption keys, queries
and HTTP schemas. LibreChat collections follow LibreChat's native schema.

The image runs `python -m jarvis api` on port 8000.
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
  origin), ELASTIC_URL (Elastic origin), and optional ORG_ID (default default).
  Preserve the encryption key for the lifetime of the database. Use encrypted
  volumes and select transport in the Mongo and Elastic URLs. Mongo stores encrypted document bodies,
  profiles, OIDC secrets, provider keys, Graph pages, checkpoints and refresh
  tokens. Operational IDs, grants, counts and routing metadata remain queryable.
* API and indexer use ELASTIC_API_KEY
  (encoded token), or ELASTIC_USERNAME and ELASTIC_PASSWORD. Use scoped roles
  on jarvis-v1. API needs read, write and maintenance for synchronous deletion and refresh. Indexer needs create_index, view_index_metadata
  and write. Keep Elastic inaccessible to end users.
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

Supply INGEST_URL (private API service origin or configured external origin) and GRAPH_SOURCES (JSON array). Each object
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

## Configured transport

Compose and Helm supply complete endpoint URLs. In Kubernetes, private
HTTP Service origins are the default and ingress terminates public HTTPS.
The backend follows the configured HTTP or HTTPS scheme without an origin
allowlist, transport switch, fallback or automatic downgrade. HTTPS uses the HTTP client’s default
certificate verification. HTTP exposes traffic, including credentials,
to observers on the network. Isolate private listeners and use trusted
networks for cleartext traffic.

Set JIBRE_URL, INGEST_URL and LIBRECHAT_INTERNAL_URL
to bare origins. JABBER_MCP_URL and TEAMS_MCP_URL require exactly /mcp. OIDC discovery,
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
and the session to /api/v1. The gateway serves Jarvis at /, the API at /api and LibreChat
at /chat. Saved chat links use /chat/c/{conversationId}. Keep the flag
disabled outside this layout. It is independent of service transport.

## User integrations

Session-authenticated requests do not require an Origin header.
Session cookies are Secure, HttpOnly and SameSite=Lax. Analytics require admin status.
GET /api/v1/settings returns the signed-in owner's LiteLLM status and two
prompt fields. `system_prompt` contains only the personal override.
`onboarding_system_prompt` contains the saved onboarding default used for
new DMs when no override exists. Each field is an empty string when absent.
Neither includes the runtime safety instructions.
Only submit keys through the signed-in settings form. Keep them out of
messages, prompts, logs and traces. See the credential lifecycle below.

Use LIBRECHAT_INTERNAL_URL for the regular LibreChat Service when enabling
skills. Without it, skill calls use LIBRECHAT_URL. Native key and chat calls require
LIBRECHAT_INTERNAL_URL and have no public fallback.
Set SKILL_CLIENTS to a JSON object keyed by Jarvis user ID.
Each entry supplies token_url, client_id, client_secret and optional scope.
Allowlist each machine client for exactly that user's existing LibreChat tenant
and account. POST /api/v1/skills takes name, description, body and optional
alwaysApply. PUT /api/v1/skills/{id}/files/SKILL.md takes content and
expectedVersion. Select the skill on the intended agent in LibreChat and
authorize unattended MCP separately. The beta management API and agent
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

Set JARVIS_MCP_TOKEN (at least 32 characters) on API and LibreChat only.
For automated channel turns, configure only `workspace-inbound` at
POST /api/mcp/inbound with the same authentication and owner header as
the interactive endpoint. Its explicit allowlist exposes connect_platform
and mining_status. It rejects send and mining enqueue calls even if requested
directly. The runtime must override stored interactive tool selections.

Configure `workspace` at POST /api/mcp with bearer authentication and X-Jarvis-User from
LibreChat's authenticated user ID. Keep these headers under server control.
connect_platform returns a signed-in browser setup link. Only the Jarvis form
accepts credentials. mining_status and enqueue_mining operate on that user's
active grants. Keep credentials and tool headers out of logs and prompts.

Set WORKER_TOKENS on API to a JSON object mapping enabled platform names
(slack, mattermost) to distinct random bearer tokens of at least 24
characters. Give each worker only its own JARVIS_WORKER_TOKEN.
Slack requires a user OAuth token.
Both workers POST to /api/v1/workers/{platform}/claim and then to
/{job_id}/heartbeat, /page or /finish under the same platform prefix.
Leases last five minutes. Page receipts, encrypted records and encrypted
checkpoints commit together. The mining: source prefix is reserved. Disconnect
removes stored credentials and cancels work. Previously mined records remain
subject to user and current platform grants.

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

For outbound messaging configure JABBER_MCP_URL as `<private-origin>/mcp`
under the private service transport policy above.
Keep the internal service private and use network policies. Supply distinct
random JABBER_MCP_TOKEN and JABBER_CONFIG_TOKEN values of at least 32 characters
to API and Jabber. Use private HTTP for in-cluster JARVIS_URL and configure XMPP transport on the connector.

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
Set `TEAMS_MCP_URL` on the API to the connector's private origin on port
8000 with path `/mcp`. Give the API and connector distinct random
`TEAMS_CONFIG_TOKEN` and `TEAMS_MCP_TOKEN` values of at least 32 characters
each. The connector uses `JARVIS_URL`, `JARVIS_CA_FILE` when needed and a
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

Automatic and repeat invitations use `send_onboarding_email` over private
MCP. The interactive `send_teams_message` tool requires an active
administrator session and a unique verified owner. It accepts a work
email and text up to 4,000 characters. Inbound
automated turns cannot call either send tool.

## Dedicated Jarvis accounts

Set `CONNECTORS_ENABLED` on the API and onboarding workloads to a JSON array
of deployed IDs from `slack`, `jabber`, `mattermost` and `teams`. It defaults to `[]`.
Helm derives the array from each connector's enabled flag. Keep Compose
profiles and this array aligned. Admin GET `/api/v1/settings/connectors`
returns the deployed catalog as `{"enabled":[]}` when none are deployed.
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
an identity clears its routing state. Jabber and Teams MCP sends accept
`config_id` and require it when multiple accounts are available.
Chat settings identify each room by account and config_id.
The API stores credentials encrypted, omits secrets on GET and retains an
omitted secret only for the unchanged service identity.

| Platform | Dedicated account fields | Identity instance | Connector bearer |
| --- | --- | --- | --- |
| teams | username, password, region | teams | TEAMS_CONFIG_TOKEN |
| jabber | jid, host, search_jid, password, muc_domains | lowercase server host | JABBER_CONFIG_TOKEN |
| slack | team_id, user_id, token | exact workspace team_id | WORKER_TOKENS.slack |
| mattermost | base_url, token | verified admin-entered site | WORKER_TOKENS.mattermost |

When Slack is deployed, administrators can POST `{"token":"…"}` to
`/api/v1/settings/slack/verify` with a bot (`xoxb-`) or user (`xoxp-`) OAuth
token. Jarvis calls Slack's `auth.test` over HTTPS and returns only `team_id`
and `user_id`. This lookup saves nothing and runs separately from creating
or editing a connection.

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
the connector bearer, configured account, endpoint and scope, both
configuration and identity responses return `credential_id` instead of a
platform token or password. This applies to dedicated accounts only.

Give each connector a separate `MONGO_URL` with only MongoDB `find` on
`jarvis.connector_credentials`. Grant the API read/write on that collection.
Never give connectors the API MongoDB login or master encryption key. The
connector reads the document by `_id = credential_id` and uses the Common
credential codec with its own configuration bearer and platform. Missing
or invalid documents require a fresh configuration before connecting.

The API publishes the encrypted document transactionally on first authorized
configuration access, including for accounts saved before this change.
Saving, disabling or deleting an account removes the previous document.
Rotating the connector bearer replaces it on the next authenticated fetch.
Roll out matching API and connector versions together. For urgent revocation,
also revoke the native credential at the platform to terminate existing access.

Each connector resolves native IDs through its own service. GET
`/api/v1/internal/{platform}` supplies a directory array of uid and email
pairs to the authenticated connector. Refresh every 60 seconds by posting
a complete snapshot to `/api/v1/internal/{platform}/identities` with
revision, instance, account and identities (uid and member_id pairs).
Use the returned configuration and revision for subsequent requests.
A changed directory or service requires refreshing the configuration.
The backend rejects duplicate IDs, mismatched accounts and stale revisions.
Encrypted mappings expire after 180 seconds. They cover senders and group
members. Receipt of a verified direct message can precede owner provisioning.
Delivery still requires a fresh connector match, current binding and ready key.

Keep /api/v1/internal on the isolated service network.
GET `/api/v1/internal/{platform}/configs` uses the platform bearer and returns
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
  welcome once. On all four connectors this DM establishes the primary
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
configuration header and bearer. After 204, fetch the full configuration.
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
Mattermost, Slack, Jabber and Teams configuration. Personal mining settings
do not affect this choice.

The first verified DM that activates a user sets the primary. The next
eligible DM sets it again when none exists. In My Connections,
`GET /api/v1/settings/primary-connection` returns `primary` (configuration ID
or null) and `connections` (objects with `config_id`, `platform` and `name`).
`PUT` to the same path with `{"config_id":"…"}` selects one for the current
user and returns the same shape. Each selection has a fresh version so a
late delivery result cannot clear a newer choice, even for the same account.

Each connector calls `POST /api/v1/internal/{platform}/replies/claim` with
its service bearer, `X-Jarvis-Config-Id` and `{"revision":"…"}` from the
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
  `POST /api/v1/internal/{platform}/replies/{id}/result` with the same auth.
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
read access to invited_rooms, credential_sync and user_prompts, write access to channel_inbox,
chat_choices, group_events and dm_channels, and transaction access to
LibreChat users and keys (read), conversations and messages (read/write).
The key lookup projects only expiry metadata for the owner and tenant. Keep
channel_services credentials restricted to the API. Both databases require
replica sets. New LibreChat conversations inherit the owner’s effective prompt and `workspace` MCP
configuration. The worker creates an empty mapped conversation when needed.
For each direct message and eligible group recipient it verifies the unique
email match and pinned owner, selects the sole history leaf (all-zero UUID for an empty chat)
and checks current credential readiness. It requests a native JWT, verifies a unique
unexpired LiteLLM key and rechecks eligibility before committing the expected parent, a
deterministic message ID and request digest to the delivery receipt.
It then calls POST /api/agents/chat/LiteLLM on LibreChat once with only
workspace-inbound tools. LibreChat owns both turn inserts and runtime execution.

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
Slack and Mattermost personal workers continue to claim explicit tasks from
Mongo, submit records and checkpoints to Jarvis, and use the existing indexer
for Elastic. Personal Jabber imports remain local through Alfred.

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
Only that user's effective prompt, `workspace` MCP and personal LiteLLM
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
reserved for walk-in replies. Missing matches or expired evidence return `unavailable` and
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

The API selects at most one message per skill.
Only current GS memberships in concrete cohort groups with the skill's
onboarding toggle on qualify.
Each group's priority is the lowest number among cohorts containing that
concrete group ID. The lowest number wins independently for each skill.
The selected messages appear in ascending order of their winning group
priority. Equal priorities have no defined
winner or order. Default supplies neither membership nor a group priority.
The separate LibreChat secure setup greeting stays unchanged.

The API encrypts the structured job body at rest and sends the same
fields to all four connectors. `text` is the raw cohort Onboarding
Message and `skills` is a required, ordered array of
`{"name":"…","message":"…"}` objects. Message-only invitations have
an empty array. Skills-only invitations can have empty text. If both are
empty, the API skips queueing before replacing any current delivery state.
The API appends no sign-in URL or suggested connections. Each connector
formats its own invitation. Mattermost renders bullets and native buttons.
Explicit native-recipient sends keep their original text.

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
`send_onboarding_email` over private MCP with email, text, skills, instance and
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
queues, records, user data and identity bindings.

The API removes search access before returning success. Shared records
retain their other recipients. Private records become versioned empty
documents. The API refreshes the index and verifies that no matching
search grants remain. An active indexing lease can require a retry.

This does not delete LDAP, messaging or LiteLLM accounts, shared content,
provider-side keys, backups, external storage or already exported telemetry.
Remove any deployment-supplied Graph source credentials separately. Legacy
unattributed hash-only receipts are retained. A write already admitted by
an external service cannot be recalled.

### Explicit onboarding sends

An administrator may POST /api/v1/settings/{platform}/{config_id}/onboard with recipient
(platform user ID, Teams work email or bare JID) and text of up to 4000 characters.
Select a configured account on a deployed platform.
Teams resolves a work email through its private MCP sender. Other
platforms require an unambiguous active onboarding destination.
Jabber uses its private MCP sender. Slack and Mattermost claim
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
prompt or the copied onboarding default and append the required safety instructions.
LibreChat stores that effective prompt in the conversation. Protect its database
accordingly. Existing chats keep their prompt. The onboarding conversation
always uses the copied onboarding default.

## Direct LibreChat inference and Jibre

LibreChat connects directly to the approved LiteLLM base using custom
endpoint LiteLLM with apiKey set to user_provided. Set the chart's
ownerLLM.baseURL and ownerLLM.models accordingly. Use LIBRECHAT_ENDPOINT
LiteLLM and a matching LIBRECHAT_MODEL on onboarding. Jarvis does
not relay inference traffic. The independent MCP bearer is for tools only.

### Existing conversations and credentials

Update LibreChat, Jibre and backend settings together. Use `LiteLLM` for
the custom endpoint, `workspace` for interactive tools and `workspace-inbound`
for restricted automated turns. Keep the internal X-Jarvis-User header.
Existing chats and keys are not renamed or deleted. In older chats select
the new endpoint and tool server, or start a new chat. Automated turns stay
on hold for conversations still pinned to the old endpoint. Review those
bindings before resuming delivery.

The worker checks the new endpoint with fresh owner authorization. An old
confirmation cannot mark it ready. Stored personal keys follow normal sync.
If the only copy is stored under the previous LibreChat endpoint, configure
the new endpoint separately. Review and retire stale keys at the provider
after the transition. Removal through Settings targets the new endpoint only.

Configure JIBRE_URL, JIBRE_TOKEN and LIBRECHAT_INTERNAL_URL on the API and
onboarding processes. Set JIBRE_URL to the private standalone Jibre origin
and LIBRECHAT_INTERNAL_URL to the stock LibreChat service origin. Use a
distinct random JIBRE_TOKEN of at least 32 characters. Keep Jibre off public
ingress and encrypt traffic across untrusted networks. LIBRECHAT_URL remains
the browser origin.

Jarvis uses JIBRE_URL only for POST /v1/token. It authenticates with
JIBRE_TOKEN and sends only the normalized `email` in the body. Jibre checks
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

Skills take effect on save. The body contains skills.md. Select 1–100
unique group IDs from the directory dropdown. Each row in the admin
`groups` array controls the invitation for one group, for example
`{"group_id":"engineering","show_in_onboarding":true,"onboarding_message":"Try the build skill."}`.
You can turn on Show in onboarding and save a nonblank message before
adding the group to a cohort. A warning icon explains that the message
has no effect until the group is configured for onboarding. Invitations
ignore groups without a cohort priority, even when another group grants
access to the same skill. Removing a group from all cohorts preserves its
settings. Adding it back makes its saved rule eligible again.
Skill access remains independent. Skills accept no publication flag or top-level
onboarding fields. Default (`null`) cannot grant access.

Catalog access requires a current OIDC membership matching a listed ID.
Use IDs shared with GS for invitation matching. Onboarding rules are
encrypted and excluded from user-facing content and personal copies.
Admin rights alone grant no access through the user catalog.

GET /api/v1/resources, GET /api/v1/resources/{id} and bodyless
POST /api/v1/resources/{id}/pull each fetch fresh OIDC UserInfo. They reject
query parameters and request bodies. The provider must return an authoritative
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

Pulling creates one encrypted personal snapshot. Repeated pulls return
the original copy without refreshing it. GET /api/v1/copies and
GET /api/v1/copies/{id} read only the signed-in owner's snapshots.
Source edits, deletion or loss of membership do not affect saved copies.
Copies contain no audience, group attribution or subscription. Saving
text does not execute it or install a LibreChat agent. Give the API read,
write and index privileges on resource_catalog and resource_copies.
