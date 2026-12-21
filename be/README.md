# Jarvis backend

Build from the repository root with `docker buildx build --build-context common=./common -f be/Dockerfile ./be`.
The named context supplies `jarvis-common`. For local development install
`./common` alongside `-r be/requirements.txt` in the same environment.
The shared package owns Jarvis MongoDB document types, BSON encryption
helpers and indexes. The backend owns connections, encryption keys, queries
and HTTP schemas. LibreChat collections follow LibreChat's native schema.

The image runs `python -m jarvis api` on port 8000.
Use the same image with `indexer` and `scraper` instead of `api`. Each role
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
  on jarvis-v1. API needs read. Indexer needs create_index, view_index_metadata
  and write. Keep Elastic inaccessible to end users.
* In Helm, the Jarvis API reads its OIDC client and issuer from the
  [shared registration](../docs/helm-deployment.md#one-oidc-registration).
  OIDC settings come exclusively from the deployment. Every API deployment requires
  OIDC_ADMIN_GROUP. Only an exact match in the signed ID token's configured
  group array grants admin access. The session and current membership must both
  qualify. Sign in again after upgrading.
  Use authorization code with PKCE, a nonempty email claim and RS256 or ES256.
  Ordinary sign-in accepts missing or false email_verified.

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

Set JIBRE_URL, LIBRECHAT_API_URL, INGEST_URL and LIBRECHAT_INTERNAL_URL
to bare origins. JABBER_MCP_URL requires exactly /mcp. OIDC discovery,
UserInfo, LiteLLM, Mattermost and skill authentication use their
configured URLs. Providers may enforce their own TLS requirements.
Microsoft Graph, its authorization endpoints and Graph continuation URLs
remain fixed to HTTPS. The connectors own Slack and XMPP transport.

## Keycloak and mock group claims

Set `OIDC_ADMIN_GROUP=/jarvis/admins`. Set `OIDC_GROUPS_CLAIM` to the exact
top-level JSON key in both the signed ID token and UserInfo. It defaults to
`groups`. For example, with `OIDC_GROUPS_CLAIM=memberOf`, emit
`{"memberOf":["/jarvis/admins"]}` in both responses. No fallback key is used.
Changing the claim requires a new sign-in and leaves the requested OAuth
scope unchanged. Use the same setting across backend roles.

Map LDAP groups to Keycloak groups, then attach a `groups` client scope
to the Jarvis client. Add a Group Membership mapper with token claim name
matching `OIDC_GROUPS_CLAIM`, full group paths enabled, and output to both ID token and UserInfo.
Use the exact paths emitted by the mapper for admin and onboarding groups.

For `https://oidcmock.dev`, include the configured claim in the signed ID token
and UserInfo response alongside the usual identity claims. For example,
with the default claim use `{"groups":["/jarvis/admins","/jarvis/engineering"]}` for an admin,
`{"groups":["/jarvis/engineering"]}` for a member or `{"groups":[]}` for
neither. Jarvis skips the unsupported `groups` scope for this issuer.
A missing or malformed ID token array grants no group privileges. Catalog
requests require current UserInfo for the same subject.

Configure `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` in the
deployment. Jarvis ignores existing MongoDB SSO settings and leaves them
untouched. Sign in again after upgrading or changing the issuer, client ID,
admin group or group claim.

## Local browser origins

The local shared-client layout uses `JARVIS_LOCAL_HTTP=true`. Use
`PUBLIC_URL=http://<configured-host>:8080` for Compose. Use the configured public port
in both URLs below when present.
Set `LIBRECHAT_URL` to
`<PUBLIC_URL>/chat` on the same origin. Register
`<PUBLIC_URL>/api/v1/auth/callback` with the OIDC client. Jarvis and LibreChat share
the OIDC client in this layout.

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
GET /api/v1/settings returns the owner's system_prompt and LiteLLM status.
Only submit keys through the signed-in settings form. Keep them out of
messages, prompts, logs and traces. See the credential lifecycle below.

Use LIBRECHAT_INTERNAL_URL for the regular LibreChat Service when enabling
skills. Without it, skill calls use LIBRECHAT_URL. Keep the
restricted LIBRECHAT_API_URL dedicated to key and chat calls.
Set SKILL_CLIENTS to a JSON object keyed by Jarvis user ID.
Each entry supplies token_url, client_id, client_secret and optional scope.
Allowlist each machine client for exactly that user's existing LibreChat tenant
and account. POST /api/v1/skills takes name, description, body and optional
alwaysApply. PUT /api/v1/skills/{id}/files/SKILL.md takes content and
expectedVersion. Select the skill on the intended agent in LibreChat and
authorize unattended MCP separately. The beta management API and agent
activation require owner-approved pilot verification on the pinned release.
LibreChat owns agent sessions, MCP transport and Scheduled Chats.

## Group onboarding and mining

Run the same image with `python -m jarvis onboarding`. Set OIDC_ISSUER to
the same issuer on both roles. Supply LIBRECHAT_URL on both and set
LIBRECHAT_MONGO_URL (including database), LIBRECHAT_ENDPOINT and LIBRECHAT_MODEL
on onboarding. Give it read access to LibreChat users and write/read access to
conversations and messages. The API alone needs the OIDC client secret.

See [one-time onboarding](../docs/onboarding.md). Presets are copied once.
For standalone LDAP or Keycloak synchronization set `GS_ENABLED=true` on
both the API and onboarding worker. GS owns directory access and writes
encrypted `people` snapshots directly to MongoDB with source `gs`. Use the
same organization, OIDC issuer, database and encryption key across roles.
BE needs no GS token or directory credentials. The onboarding worker reads
fresh snapshots every `ONBOARDING_INTERVAL` seconds (default 60), selects
the first enabled matching preset, and queues invitations once per new
enrollment. Set the GS expiry longer than the scan and reconciliation cycles.

When GS is disabled,
authenticate to discover users and use signed group claims for enrollment. The API accepts
POST /api/v1/onboarding/direct with uid and preset_id for explicit enrollment.

Use a single OpenID provider with the same subject across both clients.
Seeding waits for a unique existing LibreChat openidId matching that subject.
Email matching is disabled. The worker writes a deterministic welcome turn,
promptPrefix and `workspace` MCP selection. Check the direct Mongo schema and tool
activation against the pinned LibreChat release before production use.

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
characters. Give each worker only its own JARVIS_WORKER_TOKEN. Set JABBER_HOSTS
to exact lowercase pairs such as ["example.org=xmpp.example.org"] and
MATTERMOST_URL to the approved origin. Slack requires a user OAuth token.
Both workers POST to /api/v1/workers/{platform}/claim and then to
/{job_id}/heartbeat, /page or /finish under the same platform prefix.
Leases last five minutes. Page receipts, encrypted records and encrypted
checkpoints commit together. The mining: source prefix is reserved. Disconnect
removes stored credentials and cancels work. Previously mined records remain
subject to user and current platform grants.

## Jabber fallback

Verified onboarding permits local Alfred imports. The backend never
logs in to personal Jabber accounts. Remove obsolete Jabber worker credentials
and retire pre-migration personal credentials and queued jobs during cutover.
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

Admins manage a dedicated Jarvis account via GET, PUT and DELETE
/api/v1/settings/jabber. Supply a bare jid, approved host, password, enabled
flag and explicit allowed_recipients array of bare JIDs. Omit the password
to retain it for an unchanged account. Browser reads omit the password.
Only the configuration bearer can fetch enabled credentials from GET
/api/v1/internal/jabber. The API checks JABBER_HOSTS again at retrieval.

The send_jabber_message tool requires a uniquely linked LibreChat owner,
a current Jarvis admin session and an approved recipient. Calls submit once
with recipient and text (up to 4000 characters). Submission does not establish
delivery. Never retry an unconfirmed send automatically.

## Dedicated Jarvis accounts

Administrators connect services under Settings. Personal Slack and Mattermost
mining and Alfred uploads are separate. Receiving defaults to off. Use
GET, PUT or DELETE /api/v1/settings/{platform}. Common fields are enabled and receive_enabled.
The API stores credentials encrypted, omits secrets on GET and retains an
omitted secret only for the unchanged service identity.

| Platform | Dedicated account fields | Identity instance | Connector bearer |
| --- | --- | --- | --- |
| jabber | jid, host, password, allowed_recipients | lowercase approved host | JABBER_CONFIG_TOKEN |
| slack | team_id, user_id, token | exact workspace team_id | WORKER_TOKENS.slack |
| mattermost | base_url, user_id, token | exact configured MATTERMOST_URL | WORKER_TOKENS.mattermost |

Use the same trusted OIDC issuer and stable subject for Jarvis and LibreChat.
GS supplies authoritative directory mail and group membership. It never
selects platform IDs. Login-only deployments require a signed email_verified=true
for connector identity. Missing, expired and duplicate addresses are excluded.

Each connector resolves native IDs through its own service. GET
`/api/v1/internal/{platform}` supplies a directory array of uid and email
pairs to the authenticated connector. Refresh every 60 seconds by posting
a complete snapshot to `/api/v1/internal/{platform}/identities` with
revision, instance, account and identities (uid and member_id pairs).
Use the returned configuration and revision for subsequent requests.
A changed directory or service requires refreshing the configuration.
The backend rejects duplicate IDs, mismatched accounts and stale revisions.
Encrypted mappings expire after 180 seconds. They cover senders and group
members. Inbound routing still requires a current owner-bound conversation.

Keep /api/v1/internal on the isolated service network. GET /api/v1/internal/{platform}
returns the enabled service configuration, revision, verified peers and
UTC cutoffs. The connector checks the dedicated account and direct channel
membership. For Jabber, archive catch-up reads only missed direct messages
from the service account's own archive. Apply both service activation and
sender eligibility cutoffs before forwarding history. Ignore undated archive
records. The Jabber cursor covers the service archive. Slack and Mattermost
have separate channel cursors.

* POST /channels with revision, instance, channel_id, channel_type D, sender
  and both member IDs in members looks up since and cursor. Discovery creates no conversations.
* POST /inbound adds message_id, text and optional thread. The first authorized
  message reserves a new conversation ID and queues the encrypted turn in one
  Jarvis transaction. Replays return duplicate. The mapping includes issuer,
  organization, platform, instance, service account and channel, and pins the
  verified subject and LibreChat owner. Thread strings and /new text
  cannot redirect a message.
* POST /cursor after acknowledgement with revision, previous and cursor,
  plus channel_id for Slack and Mattermost. Refresh configuration on 409.
  Retry transport and service failures with the original stable message ID.

Each distinct platform channel ID gets a separate LibreChat history, even for
the same person and service. For example, a second Mattermost channel ID
starts with the owner’s effective prompt and only that channel’s first message. Reopening
a DM that retains its original ID continues the mapped chat. A reconnect,
worker restart or renewed eligibility for the same owner preserves
that mapping. Jarvis never copies messages, summaries or user-edited settings
from another chat.

For an explicit Jabber onboarding send, pass thread equal to `onboarding` to
send_jabber_message. Jarvis reserves the verified onboarding conversation
before submission. A conflicting existing mapping blocks that action.
An unconfirmed send can leave the reservation in place. Inbound messages
trigger private agent turns. Jarvis does not relay replies to the platform.

The onboarding process drains channel_inbox every two seconds. Grant it
read access to channel_routes, memberships, groups and onboarding,
read access to invited_rooms, credential_sync and user_prompts, write access to channel_inbox,
chat_choices, group_events and dm_channels, and transaction access to
LibreChat users (read), conversations and messages (read/write). Keep
channel_services credentials restricted to the API. Both databases require
replica sets. New LibreChat conversations inherit the owner’s effective prompt and `workspace` MCP
configuration. The worker creates an empty mapped conversation when needed.
For each direct message and eligible group recipient it verifies the unique
OIDC owner, selects the sole history leaf (all-zero UUID for an empty chat)
and checks current credential readiness. It requests a single-use chat
token and rechecks eligibility before committing the expected parent, a
deterministic message ID and request digest to the delivery receipt.
It then calls native POST /api/agents/chat/LiteLLM once with only
workspace-inbound tools. LibreChat owns both turn inserts and runtime execution.

The worker checks the persisted tenant and owner-scoped user message and
completed assistant reply every five seconds. It never resubmits an uncertain
POST. Conflicting branches, rejected requests, legacy attempts and missing
receipts after 15 minutes stop the conversation with held=true and emit
channel_turn_held. Reconcile the conversation before releasing a hold.
A crash between the durable intent and HTTP submission can require manual
recovery. Unrelated conversations remain eligible for processing. Delivered
and revoked payloads are removed. Bootstrap and receipt queries require
schema review against the deployed LibreChat version.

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
group_channels for reconnect and removal detection. Slack and Mattermost
use per-channel cursors. Jabber supports live members-only, non-anonymous
rooms with real bare JIDs. Set `muc_domains` on GET/PUT /settings/jabber
as an array of exact room service domains. Jarvis stores the list in encrypted
Mongo settings and returns it on internal configuration refresh. Missing or
empty lists disable room joins. Removing a domain invalidates the connector
revision, drops existing room access and blocks queued turns for those rooms.
Saved user choices survive rediscovery.

Send one POST /inbound per message with the same channel fields plus sender,
message_id, occurred_at (UTC ISO timestamp), text and optional thread. Use
stable platform IDs and at most 10,000 unique members. Changed membership
requires discovery before intake. Never truncate a roster. Service echoes
are excluded. A sender does not need a Jarvis account. The API independently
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
discovery) or `opt_in` (inactive on discovery). Only first discovery consults
the default. A saved choice survives policy changes, restarts and rejoining.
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
The overview includes enrolled people. The manual discovery picker excludes
them and requires current identity evidence.

Sign-in and accepted messages from verified senders count as activity.
Directory refreshes, invitations and messages delivered to other recipients
do not. Active covers the last seven days inclusive, inactive covers earlier
activity, and invited means no recorded activity. Walk-in overlaps active
or inactive when the last observed memberships match no enabled preset.
Historical activity predating collection is unavailable.

GS records direct group IDs in encrypted form before preset
selection. Without a directory source, sign-in refreshes that snapshot
from the signed group claim. These snapshots are for onboarding and reporting
only. Administrator and resource authorization use their own evidence.

`POST /api/v1/onboarding/again` accepts `{"user_ids":["<id>"]}` with up to
500 IDs. Each distinct ID gets a status and message in `results`. The first
enabled matching preset wins by ascending priority then group ID. Expired
evidence returns `unavailable`, no matching preset returns `no_match`, and
no eligible destination returns `no_recipient`. A repeat keeps existing
prompts, settings and conversations. Check an `unconfirmed` result before
resubmitting. A `queued` result lists services and does not confirm delivery.

First automatic enrollment records a pending invitation atomically. API
replicas expand it transactionally into the same encrypted ten-minute outbox
used for repeat requests. Grant API read/write access to people, enrollments
and onboarding_outbox. Only API replicas need channel credentials. Enable
each dedicated service in administrator settings. The preset's platform list
suggests connections and does not restrict delivery. Receiving, previous
contact and a LibreChat account are unnecessary for invitations.

For automatic and repeat invitations, the API queues encrypted email
addresses for enabled services. Slack and Mattermost claim id, email and
text, resolve the email independently, verify the direct channel and include
the native recipient ID in their single-use grant. The API checks that ID
against the connector snapshot and current directory. Jabber receives
`send_onboarding_email` over private MCP with email, text, instance and
account after its snapshot includes the recipient. Configure JABBER_SEARCH_JID
on the Jabber connector for trusted XEP-0055 lookup. Its allowlist still applies.
No prior DM, Jarvis session or LibreChat account is required. Existing DM
bindings are preserved. An uncertain platform write is never retried.

### Permanent user removal

An administrator can remove one other user from Overview. The API requires
`DELETE /api/v1/overview/users/{uid}` with JSON `{"confirm":"<same uid>"}`.
An invalid confirmation returns 422, self-removal 403, an unknown user 404
and conflicting identity evidence 409. Missing private cleanup configuration
returns 503. A 202 response means cleanup is pending. Disappearance from
Overview does not confirm completion.

The first transaction revokes application sessions and removes the person,
membership, enrollment, bindings, credentials, prompts, copies, invitations
and personal jobs. A permanent `user_deletions` entry blocks sign-in and
directory reimport for that organization, issuer and subject. Do not expire
these markers. Grant GS, onboarding and scraper roles read access and the
API read/write access. The API needs cleanup privileges on the affected
collections, including scraper checkpoints and channel queues.

The API worker retries pending jobs, removes owner-specific routing and
delivery records and strips the user from search ACLs. Shared records keep
their other recipients. A versioned empty document replaces private search
content. Keep the indexer running to refresh Elastic and clear `purging`.
After a three-minute drain window, the API requests private Jibre cleanup
of the verified Chat owner and local files. Existing Chat sessions can
remain active until that step. Identity conflicts or unavailable dependencies
leave the job pending. Inspect `user_deletions.status` for completion.
Completed markers keep the scoped digest, organization, issuer, creation
time and status. Temporary subject and owner fields are removed.

This does not delete LDAP, messaging or LiteLLM accounts, shared content,
provider-side keys, backups, external storage or already exported telemetry.
Remove any deployment-supplied Graph source credentials separately. Legacy
unattributed hash-only receipts are retained. A write already admitted by
an external service cannot be recalled.

### Explicit onboarding sends

An administrator may POST /api/v1/settings/{platform}/onboard with recipient
(platform user ID or approved bare JID) and text of up to 4000 characters.
The service must be enabled. Receiving is independently configurable.
The recipient must have an unambiguous active onboarding destination.
Jabber uses its private MCP sender and allowlist. Slack and Mattermost claim
a single encrypted request from GET /outbound with their current revision,
verify the two-person DM and POST /outbound/{id} with revision and channel_id.
Only HTTP 204 authorizes the connector's one send attempt. The grant expires
after ten minutes. A revision change invalidates it. Existing unrelated chats
cannot be overwritten. A 202 admin response confirms acceptance only. No
ambiguous send is retried. Incoming messages never trigger a send.

## Personal prompts and owner inference

Use PUT /api/v1/settings/prompt with a system_prompt string of up to 16000
characters. Whitespace alone restores the copied onboarding default. Jarvis stores personal
prompts encrypted in user_prompts. Give the API read/write access and onboarding
read access to that collection. New channel conversations snapshot the owner's
prompt or the copied onboarding default and append the required safety instructions.
LibreChat stores that effective prompt in the conversation. Protect its database
accordingly. Existing chats keep their prompt. The group onboarding conversation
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

Configure JIBRE_URL, JIBRE_TOKEN and LIBRECHAT_API_URL together for
the API and onboarding processes. Set both private origins according to
the private service transport policy above. Keep both off public ingress and
use encrypted transport across untrusted networks. LIBRECHAT_URL remains
the public browser origin. Use a distinct random JIBRE_TOKEN of at least
32 characters. Never share LibreChat JWT signing or encryption keys.

Jarvis authorizes the operation before requesting POST /v1/token with
owner_id, subject and purpose (keys or chat). Jibre checks the unique
OpenID owner and issues an opaque, single-use token valid for 60 seconds.
The token is sent only to the private LibreChat listener for one native
request. It is never persisted, logged, refreshed or sent to the browser.
The listener enforces purpose, owner and tenant scope. Deploy the matching
jibre-auth.cjs extension with the pinned LibreChat version.

Give the API read/write access to users, onboarding and credential_sync,
including indexes on the latter two collections. Give onboarding read/write
access to its existing onboarding records. The worker stores the verified
OIDC subject encrypted and flags the binding for API reconciliation. It
backfills existing bindings on the next directory or signed-login refresh
without rewriting user conversations. The API validates issuer, subject,
unique owner and fresh account verification. Jibre independently checks the
OpenID owner and tenant. Each owner has one key.

The API checks GET /api/keys?name=LiteLLM before writing. Existing LibreChat
credentials are preserved when there is no explicit Jarvis key revision.
If LibreChat lacks a credential, the API first uses the owner's encrypted
Jarvis key. With neither key available, configure the API-only
LITELLM_URL (the service root for /key/generate) and LITELLM_MASTER_KEY
to generate a personal key. The master is only used for generation. Without
provisioning, MISSING_KEY_MESSAGE directs the user to secure settings.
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
Each item has a kind (skill, agent or prompt_template), name, description,
body, enabled flag and 1–100 exact OIDC group IDs. A match with any listed
ID grants access. Admin rights alone grant no access through the user catalog.

GET /api/v1/resources, GET /api/v1/resources/{id} and bodyless
POST /api/v1/resources/{id}/pull each fetch fresh OIDC UserInfo. They reject
query parameters and request bodies. The provider must return an authoritative
current group array under the configured claim and the signed-in subject. A provider that echoes
login-time groups cannot guarantee prompt revocation. Jarvis requests the groups
scope except for https://oidcmock.dev. Permit access to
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
