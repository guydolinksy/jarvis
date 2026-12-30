# Shared MongoDB contracts

Install the local Python distribution `jarvis-common` from this directory.
It requires Python 3.11+ and PyMongo 4. BE receives this directory
as the named Docker build context `common`. GS builds with the repository
root as context and copies `common/`. Include pyproject.toml and the entire
src tree in each case. There is no common service or image.

## Storage

Use `jarvis_common.mongo.JarvisDatabase` to type a consumer's existing
database handle. Its attributes map each collection name to the document
type used for full reads and inserts. Native LibreChat collections remain external.

TypedDict constructors produce ordinary dictionaries without runtime
validation. Use the consumer's API validation before constructing documents.
Projections return only the requested fields. Keep updates atomic and omit
immutable identifiers from $set. Absent fields and explicit nulls differ.
For example, an absent pending_invitation excludes an enrollment from the
partial index. Preserve BSON dates, opaque bytes, and ISO strings as declared.

## Directory synchronization

BE and GS share the Jarvis database, organization and encryption key.
GS discovers all available LDAP group IDs and names even with no cohorts.
It publishes these observations to MongoDB in `discovered_groups`.
Discovery alone never triggers onboarding or grants access. Each distinct non-null
group ID in `cohorts.group_ids` participates in directory synchronization.
GS queries members only for those groups and never enumerates users.
Escape each configured ID as an LDAP filter value and substitute it
directly into `{group}` without aliases or mapping. Publish Person
records with `source="gs"`. Exclude missing or invalid addresses and
addresses shared by distinct entries in those results. A member appearing
in several groups can belong to all of them.
Use `jarvis_common.codec.ldap_uid(org, email)` for the person’s `_id`.
It computes `digest(org, "email", normalize_email(email))`. Store the
trimmed, case-folded address encrypted in `email`. Only expired rows may
clear it. Never store or hash an immutable LDAP user ID.

An address change creates a new identity. Reusing an address recreates the
same UID and could expose the previous holder’s data. Prevent reassignment
in the directory and never automatically transfer existing account bindings.

GS needs no OIDC configuration or provider
credentials. Scope LDAP users, cohorts and the catalog by organization.
Use `digest(org, group_id)` for discovered group IDs. The nonunique
`(org, priority)` index supports cohort selection within an organization.
Use the existing Fernet codec for label, groups and directory email. Keep source, expires and last_activity_at queryable.

At sign-in and session refresh, BE derives the UID directly from the
authenticated user's standard OIDC email using `ldap_uid(org, email)`.
No LDAP lookup, GS record, cohort, verification flag or custom claim is
required. Enforce authentication and account binding checks.
Use current memberships for group authorization. Trusting self-assigned
addresses can let users impersonate others. Restrict address assignment
at the provider.

BE must reject any match that would move an existing provider or native
account binding to another UID.
Store each forward and reverse slot in `identity_bindings` with a unique
`_id`, organization, canonical UID and opaque binding fingerprint in `key`.
Write both slots atomically and reject conflicting entries.

Scope domain onboarding, invitations and delivery by organization and the UID
from `ldap_uid(org, email)`. The worker needs no OIDC configuration or
claims. Keep the exact LibreChat owner and native account bindings.
Standalone Jibre exposes only `POST /v1/token`. Send only the normalized
`email`. Jibre resolves the owner once by indexed MongoDB email lookup,
checks account status and returns a native LibreChat JWT in `access_token`,
`expires_in` (60 seconds) and `owner_id`. BE and onboarding must match
`owner_id` to the pinned owner before using the bearer directly with stock
LibreChat APIs. The token is reusable until it expires 60 seconds after issuance.

Administrators can enter group IDs manually before the first sync.
BE reads the organization's `DiscoveredGroup` records with a future
`expires` timestamp directly from MongoDB. GS makes no HTTP calls to BE.
BE returns `group_id` as `id` alongside `name` in the discovery response's
`groups` list for searchable cohort group suggestions. Expiration removes
a suggestion without changing the configured cohort.

## Walk-in onboarding

On receipt of a verified direct message, record `last_activity_at` even
before LibreChat is ready. For a new walk-in, create the Jarvis user and
start onboarding when a cohort matches. For email-based walk-ins, use the same organization and
normalized email UID as GS. Store `source="walk_in"`, encrypted email and label, an encrypted
empty list in `groups`, and a BSON datetime in `expires`.

Preserve current GS membership when recording activity. GS can promote
the same organization's walk-in row in place by UID, preserving activity
and account bindings. Limit directory removals to `source="gs"` rows.

### Unmatched walk-ins

After cohorts load successfully, Overview shows the walk-in error setting
under Cohorts only when no cohort includes Default (`null`), including when
the list is empty. `PUT /admin/walk-in-error` accepts `{"message":"..."}`.
Store the encrypted override in `walk_in_errors.message` with the organization
ID as `_id`. Both GET and PUT return `message` (the saved override or an
empty string) and `default_message` (the backend's `DEFAULT_WALK_IN_ERROR`).
Missing or blank overrides use this reply:

> We couldn’t onboard you automatically. Please contact your administrator for access.

Use `default_message` as the UI placeholder so it matches the backend
default exactly. Show whether the default or a custom reply is active.
Clearing the field marks an unsaved reset. Saving it restores the default.

For a verified direct message from an unenrolled walk-in with no matching
cohort, send the custom or default reply once per inbound message through the
originating configuration and channel. Preserve account binding checks
and record activity. Use the inbound message's existing `channel_inbox`
key for deduplication. Store `pending=false` and omit `payload`. Never queue
these messages for LibreChat, even when no override exists. The sender
remains eligible for later onboarding.

## Cohorts

Each document in `cohorts` has a generated string `_id`, organization
`org`, a nonempty `group_ids` list, numeric `priority`, encrypted `prompt`,
suggested `platforms` and encrypted `onboarding_message`. A concrete group
matches current membership. Automatic LDAP onboarding considers only
matching concrete group IDs. For enrollment, Default (`null`) applies only
to new verified walk-in DMs. A Default skill rule can apply to directory
users without changing enrollment or granting LDAP membership.

On each new verified DM from an unenrolled walk-in, retry onboarding with
the cohorts available at receipt. If Default is available, enroll the
walk-in and send the welcome once. Adding Default alone leaves waiting
walk-ins untouched. Replayed DMs after user deletion do not count as new contact.

Sort matching cohorts only by priority. The lowest number wins. Equal
priorities are allowed and have no defined winner. Defaults are copied
once and grant no permissions. A Default cohort can cover walk-ins.
Manual invitations identify the chosen cohort by `cohort_id`.

`GET /cohorts` returns an array. Create with `POST /cohorts` and update or
delete with `PUT /cohorts/{id}` or `DELETE /cohorts/{id}`. Request bodies
use `group_ids`, `priority`, `system_prompt`, `platforms` and
`onboarding_message`. Responses also include the generated `id`.

## Outbound restrictions

In Restrictions, users add category, connection or channel rows and
choose Drop, Ask or Allow independently for Send as Me and Send as 🧞.
BE enforces Restrictions only for MCP `send_message`, for both sender choices.
Onboarding, automatic replies and `contact_user` keep their own authorization
checks. Only Allow can proceed to the destination freshness check. No matching
rule means Drop. Ask leaves the proposed message unsent.

`GET` and `PUT` at `/api/v1/settings/restrictions` return `{"rules": [...]}`.
PUT accepts the same shape with 0–200 rows. Each row has `scope`, `me`,
`assistant` and a boolean `trusted_private_only`. BE defaults an omitted
flag to false. When true, the rule applies only in a verified
trusted private chat. Both sender decisions use `drop`, `ask` or `allow`.

If the owner has no saved document, GET returns `{"rules":[]}` without
writing anything. The owner-scoped Jarvis MCP tool
`restrictions_initialize({rules:[...]})` atomically creates settings from
the supplied rules only when the document is absent. It returns
`{"created":true}` on creation or `{"created":false}` when settings already
exist. Preserve all saved edits, including an intentionally empty list.

Only the onboarding skill supplies the editable first category `clear intent`
with `trusted_private_only` set to true. The classifier requires the owner's
own words in a verified private chat to establish intent for that specific
sender, destination and message. Model-supplied context alone cannot
establish intent or chat trust.

Connection and channel rows can target Microsoft Graph (`platform="graph"`).

| Scope | Additional fields |
| --- | --- |
| `category` | `name` and `description` for classification |
| `connection` | `platform` and `connection` (exact configuration ID) |
| `channel` | `platform`, `connection` and `channel` (exact channel ID) |

Match channel first, then connection. Classify categories only if neither matches.
Within the highest matching scope, Drop takes precedence over Ask,
then Allow, for the selected sender.

BE derives the organization and owner from the authenticated session.
Accept no client-supplied owner fields. Store one `Restrictions` document
in `restrictions` with the owner's UID as `_id`, organization `org` and
the entire rule list encrypted in `rules`. Scope reads, updates and
user deletion by both `org` and `_id`. Each save increments the integer
`users.restrictions_revision` in the same transaction as the rules update
to serialize saves with user deletion. The first save creates the field.

### Ask delivery

Outside the owner's verified primary DM, Ask forwards one private request
to that DM only. It quotes the proposed sender, configuration, destination,
text, original `at` and verified originating conversation and message IDs.
In the primary DM, ask there without forwarding again. Drop the request
when the route is missing, ambiguous or unreachable, or the complete request
cannot fit in one post. No alternate destination is eligible.

`channel_inbox` stores a delivery-only `AskReceipt` with `pending=false`.
Its ID deduplicates the proposal and verified origin for that organization
and owner. A `queued` receipt contains the encrypted request and routing
evidence in `private_body`, a contact sequence, ready time, five-minute
`ask_until` deadline and one job pinned to the primary version. Before
claiming, BE rechecks the route and Restrictions. A claimed job records
the route revision and its own five-minute result deadline. The receipt
stays `queued` until delivery is resolved.

On completion BE retains only `_id`, `org`, `private_uid`, `pending=false`
and `ask_status` (`delivered`, `drop` or `uncertain`). Only `delivered`
confirms delivery of the question. Do not retry uncertain delivery.
No status records approval or authorizes a send.

The native LibreChat skill **Jarvis - Approval Replies** interprets the
authenticated owner's reply in the verified primary DM. If the owner clearly
approves one identifiable proposal, the skill reissues `send_message` once
with the exact sender, configuration, destination, text and original `at`.
BE rechecks current authorization and Restrictions. An allowed send still
requires a fresh destination check. The skill stops on another Ask.
Refusals, ambiguous replies, edits and unverified context do not trigger a reissue.

## Personal MCP credentials

Onboarding manages each user's personal Jarvis credential in LibreChat.
Generate a 43-character token with `secrets.token_urlsafe(32)`. In
`jarvis.mcp_credentials`, store one `MCPCredential` per Jarvis UID as
`_id`, with organization `org`, the 24-hex-character LibreChat ID in
`owner`, `digest = sha256(raw_token.encode("ascii")).hexdigest()` and
boolean `active`. Never persist the raw token in this collection. BE API
startup creates unique indexes on `(org, digest)` and `(org, owner)`.

LibreChat sends `Authorization: Bearer {{JARVIS_USER_KEY}}` to the dedicated
`jarvis` MCP gateway at `http://mcp:8000/api/mcp`. Give the gateway read-only
access to this collection and match its `ORG_ID` to BE (default `default`).
For each request the gateway requires exactly one bearer, looks up the
active row by organization and digest, and ignores caller identity headers.

For tool listing and calls, the gateway forwards the same personal bearer
to private BE at `POST /internal/tools` on port 8002. Send the verified
`uid`, `owner`, `org` and `operation` (`list` or `call`), plus the tool
`name` and `arguments` for calls. BE independently checks the proof,
organization, owner binding, enrollment and access flags on every operation.
Only the gateway serves `/api/mcp`. No service token is involved.

## MCP turn scope

Authenticated catalog discovery needs no turn IDs. Check scope before each
direct or programmatic tool call. PUBLIC still requires owner authorization.
PRIVATE requires database evidence of the verified owner's current primary
DM, authenticated interactive LibreChat UI turn or approved native schedule
run. IDs only correlate records. Missing or ambiguous evidence, lookup
errors and caller claims cannot establish PRIVATE scope.

API startup indexes `channel_inbox` by `(org, native_cid, response_id)`.
The optional fields `turn_uid`, `turn_owner` and `turn_message_id` identify
the Jarvis user, LibreChat owner and native input message. Check
`turn_verified_dm`, `turn_primary_version`, `turn_sender_hash` and
`turn_activation` against the current primary connection and account
binding before treating a connector turn as private.

Native schedules are PUBLIC unless approved for PRIVATE access. Resolve
the run through its native conversation mapping. API startup creates a
unique index on `(org, uid, owner, schedule_id)` in `private_schedules`.
Each approval records the approved `definition_hash`, integer `revision`
and UTC BSON date `approved_at`. A changed definition loses private access.
BE increments `users.schedule_scope_revision` in the approval transaction
to serialize approval writes with synchronous user deletion.

## Private connector sending

Each standalone connector installs `jarvis_common` and starts
`jarvis_common.personal.start_personal_server(platform, handler=None, *, service_handler=None)` with
its literal platform name. The daemon listens privately on port 8091.
Keep this port off public ingress. No internal service bearer is used.
Connectors use the private BE origin in `JARVIS_URL` on port 8000 for
`/api/v1/internal/*` and `/api/v1/workers/*`.
Public BE serves the other routes, including health, on port 8001.

Send `POST /send` with exactly six nonblank UTF-8 JSON string fields,
`user_id`, `config_id`, `channel`, `text`, `at` and `as`. Use the exact service
configuration ID and native destination. Supply `at` as an ISO 8601 timestamp
with seconds, optional fractional seconds and an explicit offset, such as
`2026-01-01T12:00:00Z` or `2026-01-01T14:00:00+02:00`. Future timestamps
are invalid. Limit text to 4,000 characters.
Supply a single Content-Length up to 256 KiB. The socket read timeout is
10 seconds. The listener rejects extra fields, including credentials.

Set `as` to `me` for the personal handler or `assistant` for the service
handler. A missing handler returns 501 without switching identities.
On chat platforms the service handler receives only the six request fields.
The trusted service host obtains the current session for that configuration
and verifies the service account and destination.

For personal sends and both email identities, the session broker posts only
`user_id`, `config_id`, `channel`, `as` and `at` to
`/api/v1/workers/{platform}/personal`. BE checks current
owner, configuration, account binding and permission and returns only
`credential_id`. The broker resolves the temporary MongoDB record
described below. Its encrypted JSON contains those same five fields plus
`allow_send`, `config` and `credentials`. Require exact matching values
and boolean true for `allow_send` before adding the three authorized
fields to the handler payload. Missing or disabled access returns 403.

The synchronous handler receives the decoded dictionary once and returns
`(status, body)`. Verify the selected account and destination. Immediately
before sending, check the destination for messages newer than `at`. Return
409 if any exist or 424 if freshness cannot be established. Neither outcome
permits sending. Keep credentials and request bodies out of logs.
Return 200 with `{"message_id":"…"}` on confirmed success. Errors contain
only `error` with the corresponding value below.

| Status | Error |
| --- | --- |
| 403 | `forbidden` |
| 409 | `stale` |
| 424 | `freshness_unavailable` |
| 501 | `unsupported` (returned when no handler is installed) |
| 422 | `invalid` |
| 503 | `unavailable` |
| 502 | `uncertain` |

Handler exceptions and invalid results count as uncertain. Do not retry
an uncertain send. The listener does not evaluate Restrictions or approvals.

## Connector intervals

Administrators set whole seconds per configuration. Require each applicable
top-level field on create, full PUT, stored `channel_services` documents and
admin configuration responses. PATCH may retain valid unchanged fields.
The `StoredChannelService` variants specify the required fields by platform.
A dash marks an inapplicable field. There are no default intervals.

| Platform | `poll_interval_seconds` | `sync_interval_seconds` |
| --- | --- | --- |
| Slack | 1–120 | 1–86400 for personal imports |
| Mattermost | 1–120 | 1–86400 for personal imports |
| Teams | 1–120 | — |
| Jabber | 1–120 for directory refresh | — |
| Telegram | 1–20 for long poll timeout | — |
| Email | 1–120 for service IMAP | 1–86400 for personal IMAP imports |
| Microsoft Graph | — | 1–86400 for service and personal mail |

Require `poll_interval_seconds` at the top level of chat worker configuration
responses, including responses to identity publication. Keep XMPP live.
BE schedules recurring imports using the selected service configuration's
`sync_interval_seconds`. For missing or invalid data, report the specific
field and expected range without exposing credentials. Stop the affected
poll or sync until the configuration is valid. Do not substitute a timer.

For recurring imports, BE can record the UTC BSON date `next_sync_from`
on `mining` and `scrapers`. Recalculate the next regular `due` time from
that date plus the current interval. Leave retries and active leases alone.

An interval edit preserves service identity, sessions, grants, cursors,
conversations, routing revision and pending deliveries. Keep intervals out
of identity and delivery checks. They do not control protocol heartbeats,
live streams, retry backoff, internal job polling or outbound queues.

## Connector identity

Each `channel_services` document uses a stable opaque 32-character hex
`config_id` as its `_id`. The matching `channel_routes` document uses
the same `_id`. Both store `org` and `platform`. The service stores
an `identity` digest of organization, platform, normalized
native instance and service account. Different accounts can share a server.
Keep the native instance distinct from the configuration ID.

Store the optional display `name` on `ChannelService` outside worker
settings. Duplicate names are allowed. Use `config_id` for identity.
Admin POST and PUT accept a name of 1–100 characters after trimming.
Omitting it on PUT preserves the existing name. When no name is stored,
use the platform display name.

`PATCH settings/{platform}/{config_id}` accepts `{"name":"..."}` and
returns 204. A rename changes only the name, preserving credentials,
routing, revision and invitation state. Admin configurations and
`invitation_status[config_id]` return the current display name. Show the
name with a status icon and color, omitting the URL and account.

Saving an account immediately activates sending and receiving. Removing
it stops both. Deployment controls, authorization and individual chat
preferences still apply independently.

For chat connectors, `GET /api/v1/internal/{platform}/configs` lists all configured accounts as
`{"configs":[{"config_id":"…","revision":"…"}]}`. All other internal
connector requests and BE invitation and send calls require
`X-Jarvis-Config-Id`. Check the configuration against the authorized
organization and platform. Reject ambiguous targets. Scope sessions,
credentials, cursors and routing to the selected configuration.

Store `config_id` on DM channels, invited rooms, group events and channel
inbox entries. Use the same ID as the outbox `service` value.

Slack, Mattermost, Jabber and Teams each resolve incoming senders, group members
and outbound recipients within their own platform instance.
Require an unambiguous native account and normalized email within the
organization. A verified direct message can precede GS discovery.
Keep account binding and current group membership checks for group routing.
A proactive invitation can precede a first login, direct chat or LibreChat account.
For these four platforms, store encrypted email for proactive invitations and encrypted recipient
for explicit native sends. A connector must reject
missing or ambiguous matches. An invitation grants no inbound access.

For directory-backed platforms, ChannelRoute stores the encrypted identities snapshot and
its BSON datetime expiry in identities_until. Require a fresh snapshot
for inbound routing, scoped to service instance, account and revision.
For directory-backed platforms, only the connector resolves a directory
email to a native member ID.

### Telegram private messages

Each Telegram configuration identifies one bot on `api.telegram.org`.
Use the numeric bot ID from the token prefix for account identity.
Rotating a token for the same bot preserves the configuration and read
position. Store long-poll progress in `channel_routes.cursor`, independently
of per-user bindings.

A private message or plain `/start` can enroll a walk-in through Default
without sign-in or email. Ignore group updates. Keep the enrollment
message and linking commands out of LibreChat. For standalone users,
`telegram_uid(org, peer)` computes `digest(org, "telegram", peer)` from the
verified, canonical positive decimal user ID string. The UID spans bots
within the organization. Store `source="telegram"`, encrypted `telegram_peer`,
no email and an encrypted empty group list on the person. Telegram
invitation jobs use the UID without email. Resolve delivery only through
a verified peer for the destination bot and configuration.

Use `telegram_address(uid)` only for downstream APIs requiring an email.
It produces `<uid>@telegram.jarvis.invalid`. The entire domain is reserved.
`is_telegram_address(value)` checks the normalized suffix. GS skips these
addresses and `ldap_uid` rejects them. Never use them for sign-in,
directory membership or message delivery.

Link Accounts in My Connections is optional, including for existing
standalone users. Store a short-lived challenge in `telegram_links` with
the nonce digest as `_id`, organization `org`, `config_id`, domain `uid`,
bot ID digest `account`, encrypted `email` and UTC BSON datetime `expires`.
A private start link can claim the challenge once. Record `claim_id`,
encrypted `peer`, `code_hash` and `attempts` for confirmation. Keep the raw
nonce and confirmation code out of storage. Check expiry and bot scope
explicitly. The TTL index only cleans up expired records. Indexes on
`(org, uid)` and `(org, config_id)` support user and configuration removal.

Require proof of both accounts and explicit confirmation of the Telegram
ID in the signed-in UI before granting domain access. Serialize changes
with `users.telegram_link_version`. Keep verified peers in encrypted
`channel_routes.identities` and reserve both directions in `identity_bindings`.
Reject conflicting domain bindings. Apply confirmed links only to future
messages. Leave previous conversations and credentials isolated.

## Alfred device pairing

Alfred opens My Connections so the signed-in user can review the device
name and explicitly confirm pairing within ten minutes. Only the owner
can list or revoke their devices. The desktop keeps its credential in
the OS credential store and checks status with that bearer. A pending
device receives 202, an active device receives 200, and an invalid,
expired or revoked credential receives 403.

Alternatively, the signed-in owner can generate a single-use code in
My Connections and enter it in Alfred. Under `/api/alfred`, same-origin
`POST /codes` with `{}` returns the code and UTC `expires_at`. A new code
replaces the previous one. `DELETE /codes` cancels it and returns 204.

Generate 20 random characters from `ABCDEFGHJKLMNPQRSTUVWXYZ23456789`
and display five groups of four separated by hyphens. Uppercase the input
and remove spaces and hyphens before hashing. Store only the latest
`users.alfred_pairing` with `code_hash` and UTC BSON `expires` ten minutes
after issuance. API startup creates a unique sparse index on
`alfred_pairing.code_hash` alone. Do not apply TTL to users.
Native `POST /redeem` accepts `code`, `name` and `credential`. Check the
organization, active owner and expiry, then atomically consume the code
and create the active device. Invalid, used or expired codes return 404.

Store devices in `alfred_devices`, separate from upload and route tokens.
Both states have an opaque string `_id`, `org`, `name` and a unique
`token_hash`. Store only hashes of the credential and pairing state.

- `PendingAlfredDevice` adds a unique `state_hash` and UTC BSON date
  `expires`. Check expiry explicitly when previewing or registering.
  The TTL index handles cleanup.
- `ActiveAlfredDevice` adds the signed-in owner's `uid` and UTC BSON date
  `created_at`. Registration atomically consumes the unexpired state by
  unsetting both `state_hash` and `expires` while setting the owner and
  creation time. Preserve the device ID and credential hash.

The sparse unique state index excludes active devices. Scope listing and
revocation by the indexed pair `(org, uid)` and include the device ID
when revoking.

### Device credential renewal

Alfred generates each credential with `secrets.token_urlsafe(32)` and saves
it in the native vault before submitting it. Native `POST /renew` uses the
current active bearer and a fresh `credential` in the body. Recheck the
active account and rotate the hash in place, preserving the device ID,
owner, creation time and grants. Keep codes and credentials out of URLs,
logs, validation errors and configuration. Only code issuance displays
the code. No response echoes submitted secrets.

Rotation appends the previous hash to `retired_token_hashes` in the same
update that replaces `token_hash`. The array is optional before the first
rotation. Reject a proposed credential if its hash matches a current hash
or any retired hash on a stored device. API startup creates a sparse,
nonunique multikey index on `retired_token_hashes` for this equality lookup.

On activation or rotation set UTC BSON dates `renew_after` at 60 days and
`credential_expires_at` at 90 days. Enforce expiry during authentication.
Keep `expires` exclusive to pending browser devices. Credential expiry
does not delete a paired device. Successful redemption and renewal return
200 with `id`, `name`, `created_at` and both renewal dates in UTC ISO 8601.
Active `GET /status` includes both dates. Existing pairings without these
fields return null for both and are due immediately. Their credentials
remain valid until first rotation unless revoked.

## Slack polling

Require an explicit Slack `config_id` on the personal connection and store
it on the owner's `mining` document. Check that the selected service belongs
to the organization and matches the workspace. A workspace cannot select
a service, even if only one matches. Reject missing or invalid bindings
with a specific safe error. Do not adopt or repair unbound grants.

Set `continuous` to true and use `status`, `due` and the worker
lease to schedule polls. Advance the encrypted checkpoint only after
acceptance. Keep this progress separate from the service bot's read position.

## Microsoft Graph mail

Administrators add Microsoft Graph in Connectors. Store each Jarvis mailbox
configuration in `channel_services` with `platform="graph"` and encrypted
settings. Owners authorize personal mailboxes separately in My Connections.
Derive the owner from the signed-in session. Mail access grants no calendar access.

Store temporary authorization in `graph_oauth`. Bind the request to `org`,
`uid`, `config_id` and `session`, including the initiating administrator for
a service mailbox. Encrypt `state`. Check the UTC BSON date `expires` before
consuming the request once. The API creates a zero-delay TTL index for cleanup.

Keep each delegated grant in `scrapers` with its own `org`, `config_id`,
`source_id`, binding, encrypted mailbox, account digest and polling state.
Service grants set `service` to true and omit `uid`. Personal grants carry
the verified owner's `uid` and their own `allow_send` decision. Check
readiness (`ready`) and the current binding before use. Keep refresh tokens
and checkpoints encrypted and separate for each grant.

## Email and Outlook

In My Connections, each administrator-defined email site has its own
IMAP password and Allow send setting (off by default). SMTP inherits
the IMAP password by default. Owners can set a separate SMTP password.
Both logins use the signed-in email address. Only administrators set
hosts and ports. Keep service SMTP for onboarding separate from personal
sending. Outlook uploads remain independent of Jabber uploads.

`GET /api/v1/platforms` includes one email entry per configuration,
including saved stale entries. Return `platform=email`, `name`,
`configured`, `status`, `continuous` and `config` with `config_id`,
`allow_send` and `smtp_inherit`. Names can repeat. Never return passwords.
`PUT /api/v1/platforms/email` accepts only that config and a
`credentials` object with optional `password` and `smtp_password`.
Retain omitted secrets only for unchanged bindings. Require passwords for
new or changed bindings and a new SMTP override. Inheritance clears
the override. Use `DELETE /api/v1/platforms/email?config_id=…` to revoke
one site and supply a configuration ID query parameter for individual sync.

### Import grant lifetime

The optional `grant_epoch` string in `alfred` and `mining` identifies one
continuous grant. Preserve it through credential rotation and checkpoint
updates. Issue a fresh value when the owner reconnects after revocation.

### Alfred upload tokens

Keep both upload tokens in `alfred` as separate documents with unique
`token_hash` values. Jabber uses the user's UID as `_id` and omits
`platform` and `uid`. Outlook uses `digest(org, uid, "outlook")` as `_id`
and stores `uid` and `platform="outlook"`. Verify the organization and
upload platform before accepting records. Remove both tokens on user
deletion.

### Personal inbox mining

Store the email service in `channel_services` with `platform="email"` and
encrypted settings. As with Mattermost, pin the selected service in
`mining.config_id` and keep the personal configuration, credentials and
checkpoint encrypted. Use the verified user's email as the IMAP username.
Keep the personal app password separate from the SMTP service password.
Store any generated personal access token ID inside encrypted
`credentials`. The optional `continuous` flag controls recurring mining.

Enable `email` in `CONNECTORS_ENABLED`. Validate the current site and
SMTP binding before sending. Personal sends resolve only `smtp_host`,
`smtp_port` and the owner's email as `username` in config, plus the
effective SMTP `password` in credentials. Never include the SMTP override
in a mining claim.

Use `POST /api/v1/workers/email/claim` for personal imports. The claim includes
`config` with `config_id`, `imap_host`, `imap_port` and `username`, plus
`credential_id`. Resolve only the IMAP password via `claim_credentials`.
Read INBOX using implicit TLS. Use the
existing `/{job_id}/heartbeat`, `/{job_id}/page` and `/{job_id}/finish`
routes under the same worker prefix. Advance the checkpoint only after
BE accepts the page. After success, BE schedules the next run using
the selected email configuration's `sync_interval_seconds`.

### Service IMAP inbox

BE schedules each service mailbox using `poll_interval_seconds` and the
last accepted page's UTC `channel_services.inbox.checked`. The optional
`inbox` field belongs only to the email configuration. Graph uses
`sync_interval_seconds` for both service and personal mail.

Post `{}` to `/api/v1/workers/email/inbox/claim`. A claim stores a lease
digest in `inbox.lease` and a five-minute UTC expiry in `inbox.until`,
preserving any previous `checked` and `checkpoint`. The job ID is the
configuration ID. Submit the lease, checkpoint and up to 20 messages to
`/api/v1/workers/email/inbox/{job_id}/page`.

The first page and every change of IMAP `uidvalidity` require an empty
baseline. Otherwise message UIDs increase strictly beyond the prior
`last_uid` through the submitted `last_uid`. With a matching unexpired
lease, BE commits accepted inbound receipts and replaces `inbox` with
`checked` and `checkpoint` (`uidvalidity`, `last_uid`) in one transaction.
This releases the lease and leaves personal import progress untouched.

### SMTP onboarding

Reuse `onboarding_outbox` with the selected email service ID in `service`.
On claim, set `state` to `granted` and store only the lease digest in
`lease`. Match the result to that job and lease.

Post `{}` to `/api/v1/workers/email/outbound/claim`.
BE returns 204 when idle. A claim includes `job_id`, `lease`, `config_id`,
`smtp_host`, `smtp_port`, `username`, `credential_id`, `recipient`, `subject`,
`text` and the ordered `skills` array of `{name, message}` objects.
When supplied, pair each `skill_urls` entry with the skill at the same
position for the HTML part only.
Resolve the service SMTP password via `claim_credentials`. Use implicit
TLS and the service username as From. Report a definitive
outcome to `POST /api/v1/workers/email/outbound/{job_id}/result` with
`lease` and boolean `success`. Do not replay an uncertain send or infer
failure from a missing result.

## Interactive channel replies

Relay only the completed answer or safe generation error (including HTTP
429) from the exact turn submitted for a verified connector message.
Never relay answers generated directly in the LibreChat UI.

For a one-to-one DM, BE stores the result in encrypted `reply` with the
original channel, thread, message, sender and owner binding. `reply_ready`
is the BSON datetime used to order claims.

Connectors claim once through `POST /internal/{platform}/replies/claim`
with the current route revision. BE rechecks authorization and consumes
both reply fields atomically. Send as Jarvis through the originating
configuration, channel and thread. Do not repeat an uncertain send.

BE's `direct_claim` records the receipt ID as a claimed job in
`private_jobs`, with `private_uid` and `private_ready`. The encrypted
`private_body` holds the owner and sender. Only a matching primary
selection adds fallback text to the body and `primary_version` to the job.

### Private group replies

Each eligible member with the group active, including the original sender,
gets a separate LibreChat conversation for that group. Deliver each result
by DM through that member's primary Jarvis connection. Never post a result
to the group. Group membership alone grants no access.

Users can select a primary in My Connections. The verified connection that
triggers activation becomes primary. If the primary is definitively
unreachable, clear it. With no primary, use onboarding-style DMs across all
eligible Mattermost, Teams, Jabber, Slack and Telegram configurations. The user's
next verified DM establishes the primary. An uncertain send does not
justify fallback or another attempt.

The user document stores the selected configuration ID in `primary_connection`
and a fresh `primary_version` for each selection. The optional encrypted
`primary_peer` pins the verified native recipient to that configuration.
Clear all three fields together when removing the selection.
An unreachable result can clear only the matching selection and version.

On group receipts, `interactive` is true for the sender and false for
other members. Both values allow private delivery. Legacy receipts
without the field cannot stage a reply.

The group receipt stores the member's `private_uid`, BSON datetime
`private_ready` and encrypted `private_body` containing owner ID and text.
BE rechecks group access and owner binding before scheduling and claiming.
Each `private_jobs` entry pins a destination `config_id` and its route
activation (`since`). Only a primary job carries `primary_version`.
Changing the primary reschedules queued primary jobs and leaves claimed
jobs and existing fallback destinations alone.

A delivery claim marks the job `claimed` and records the route
`revision`. Match results by job ID, configuration and revision. Remove
the private fields when no jobs remain.

### Pinned DMs and result callbacks

When a `kind: private` claim includes `channel_id`, validate the exact
existing DM and recipient. Do not open, create or substitute a chat.
BE records the job ID as `pinned_claim` inside the encrypted body.

Report direct, private and verification results to
`POST /internal/{platform}/replies/{job_id}/result` with the claiming
configuration, `revision` and `status`. BE consumes `reason` during routing.

| Outcome | Callback fields in addition to `revision` |
| --- | --- |
| Confirmed send or verification | `"status":"success"`. Include the resolved `channel_id` for legacy verification. |
| Definitively missing DM on a direct, pinned private or verification claim | `"status":"unreachable","reason":"chat_not_found"` |
| Definitively missing or blocked peer | `"status":"unreachable"`. Omit `reason`. |
| Ambiguous lookup, uncertain write or other inconclusive result | `"status":"unknown"`. Omit `reason`. |

For a matching primary, a definitively missing chat allows default DM
delivery through the same eligible configuration. Other unreachable
results exclude that destination from fallback. An unknown result
authorizes neither fallback nor retry.

### Conversation mapping and failures

Saving changed account settings records `pending_edit` inside encrypted
`ChannelService.settings`. The save changes only server configuration.
It leaves the primary, mappings, queued work and chat progress untouched
and triggers no check. Credential rotation keeps the existing DM.
After a server or service account change, BE requests verification on
demand when the next message needs the mapping. Verify the same chat and
user before resuming delivery. A reused channel or peer ID alone is
insufficient.

`DMChannel.origin` encrypts the last proven policy, channel ID, recipient
and message ID when known. The optional `verification` document starts
in `dormant` state with the user ID, service activation and any primary
version. A verified inbound DM can establish continuity. If an outbound
primary job needs verification, BE marks it `claimed` with a separate
`v`-prefixed ID and route revision. This read-only claim carries no answer.
Success queues delivery with a fresh job ID. Once continuity is proven, BE clears
`verification` and stores the current channel digest in `source_scope`,
preserving the mapping's original `_id` and conversation history.

For a legacy verification request with `channel_id: null`, look up a
unique existing DM by recipient and verified email. Do not open or
create a DM. On success, return `channel_id` in the result body so BE
can compare its digest with the stored mapping. Return `unknown` when
the lookup cannot prove continuity and `unreachable` for definitive absence.
If the chat is definitively unavailable, clear the matching primary and
use the default DMs. Uncertain evidence cannot authorize a binding
transfer, resend or fallback.

`ChannelInbox.cid` orders the queue even when LibreChat replaces a
conversation. BE records the reserved or submitted destination in
`native_cid`. On `DMChannel` and `ChatChoice`, `native_cid` overrides the
original destination, `native_scope` binds the replacement to the user,
owner, tenant and queue, and `native_empty` tracks first-turn eligibility.

`deferred_since` records when deferral began. Terminal failures set
`pending` to false and record `failed` and `failure_reason`. Fail legacy
`held` receipts without replay so later turns can proceed.

## Invitation text and onboarding skills

For automatic invitations, use the Onboarding Message from the matching
cohort with the lowest numeric priority. Manual invitations use the
explicitly selected cohort.

BE sends Slack, Jabber, Mattermost, Teams, Telegram and email the same invitation content.
`text` contains the raw cohort message. `skills` is an ordered array of
`{"name": "...", "message": "..."}` objects, empty when none qualify.
Each connector renders the text followed by the skills in the supplied
order. Neither BE nor the connectors append a sign-in URL or suggested
connections. Mattermost uses bullets and native action buttons. Telegram
attaches an inline keyboard to the final welcome chunk when skills are
present, with one button per skill in the supplied order.

`enrollments.pending_invitation` snapshots only the encrypted
`onboarding_message`. Keep `enrollments.suggestions` for the separate
LibreChat greeting. For proactive invitations, encrypt the complete
`InvitationBody` object in `onboarding_outbox.body`. Explicit native
recipient sends still encrypt a plain string in that field.

### Slack buttons and labeled invitation links

BE stores one `OnboardingActions` document in `onboarding_actions` keyed
by invitation job ID. Bind it to `org`, `uid`, `platform`, `config_id` and
`configuration`. Encrypt the ordered `actions` and any `peer` and `channel`
bindings. Use `version` for concurrent changes. API startup indexes
`(org, uid, config_id)` and `(org, config_id)` for cleanup and creates a
zero-delay TTL index on the UTC BSON date `expires`. Check the 24-hour
expiry on every use, even if MongoDB has yet to delete the record.

Slack receives opaque `callback_data` in skill order and handles Block Kit
actions through Socket Mode. Bind each button to the actual welcome post in
the intended DM. Check the current configuration, workspace, recipient,
DM and post before atomically consuming a button. Submit its stored skill
name once as the verified user's reply. Update the original post with
the remaining buttons in order, guarding against stale updates.

Teams, Jabber and HTML email use the parallel `skill_urls` array to link
each skill name. Preserve authored links and omit generated action URLs
from plain text. Opening or previewing a link does not consume it. Only
the authenticated intended owner can confirm an unexpired action once.
Teams and Jabber submit the stored name as a private reply. Email opens
the corresponding setup information in Jarvis.

### Skill access and onboarding

Resources shows the owner's native LibreChat skills. Manual pulls and all
three automatic installation modes match skills by native name and add
missing skills to the owner's account.
If checksums differ, offer an explicit pull and preserve personal edits
until the owner chooses to replace them. Jarvis keeps catalog definitions
in `resource_catalog`. Personal agents and prompt templates continue to
use `resource_copies`.

When `push` or `always` wins, add only the catalog ID to the owner's
`enrollments.pending_skills` list. Deduplicate IDs with `$addToSet`.
Keep skill content and credentials out of the queue. Set `skills_due`
to the current UTC BSON datetime and generate a fresh `skills_revision`
string when queuing work. The API worker claims the earliest due enrollment
in its organization by advancing the due time two minutes. It matches
the revision when removing processed IDs and unsets all three queue
fields once the list is empty. A stale worker cannot clear a newer batch.

Each row in Allowed groups, including Default, has one dropdown. Choosing
`option`, `push` or `always` on Default includes the skill in the
priority decision for everyone at onboarding, including directory users.

| Choice | Mode | What happens |
| --- | --- | --- |
| Available in UI | `pull` | Eligible users can pull the skill from Resources. Onboarding takes no action. |
| Auto install | `push` | Silently install a personal copy. |
| Highlight in onboarding | `option` | Automatically install a personal copy before sending the welcome, then highlight the skill with its required message. |
| Auto use | `always` | Silently install a personal copy and enable native LibreChat `alwaysApply`. |

Only Highlight in onboarding enables the message editor and requires a nonblank
message. Preserve the text when changing modes. Allow saving the mode
and message before a cohort lists a directory group. For such groups,
show a warning icon with a tooltip explaining that onboarding actions
require a configured cohort. Keep the settings when the group leaves all
cohorts. All three automatic modes work on Default even without a Default cohort.

A verified button click or confirmed action link submits `Onboard skill <name>`
as a visible, normal LibreChat user turn using the stored skill name.
Typed replies pass through unchanged. Neither action nor a typed reply
installs a skill.

On import, retain explicit group rules and honor an explicit Default row.
If Default is absent, copy the imported `option`, `push` or `always` mode and message
to Default. When several distinct choices qualify, let the administrator
choose in the import draft. Export each mode and its saved message unchanged.
Preserve existing selections and personal edits.

Skill requests and responses contain 1–100 rows with unique group IDs in
`groups`. Each row contains `group_id`, `mode` and a string
`onboarding_message`. LDAP groups require current membership. A Default
row uses `group_id: null`. Keep offered skills accessible to their
recipients. Default pull alone remains limited to Default walk-ins with
a configured Default cohort. Default grants no access to other groups'
skills, agents or prompt templates.

In `resource_catalog`, use the generated `_id` as the resource ID. Store
`kind` and the list of allowed group IDs in `groups` for indexed access
checks. Omit `enabled` for skills. Encrypt `ResourceContent` in `content`,
including kind, name, description, the `skills.md` body and the per-group
rows in `skill_groups`. Derive the indexed IDs from those same rows.
An indexed null alone cannot authorize access. Check the Default row
and its eligibility conditions before granting the skill.

For onboarding, ignore directory groups without a configured cohort.
Each matching row uses the lowest numeric priority of the cohorts that
list its group. Default `option`, `push` and `always` rank last if no cohort lists
Default. Select one matching row per skill by lowest numeric priority,
including `pull`. A winning `pull` suppresses lower-priority offers and
automatic pushes. Only winning `option` rows add messages to the welcome.
Order them by ascending priority. Equal priorities have no tie-breaker
for selection or ordering.

Agents and prompt templates retain their `enabled` flag and list of
string group IDs.

## Invitation outcomes

For each onboarding attempt, replace `users.invitation_delivery` with one
entry per targeted configuration, keyed by `config_id`. Store `platform`
and an encrypted `destination` containing the native instance and account.
Set each `job_id` to
the corresponding outbox ID and `status` to `initiated`. Set `updated_at`
to the current UTC datetime when initializing or changing that connector's
status. Older entries may omit `updated_at`. Accept a result
only for the current job and authorized connector while still initiated.
A confirmed send records `success`. A definite rejection or missing or
ambiguous recipient records `failure`. Keep uncertain sends initiated
without resending. Invitations have no deadline or outbox TTL.

Record `people.discovered_at` on creation and `enrollments.enrolled_at`
on enrollment as UTC BSON datetimes. Preserve discovery time across GS
refreshes. Fresh discovery after deletion starts a new lifecycle. Replayed
DMs from a previous lifecycle cannot establish activity or suppress a new
invitation. A confirmed invitation remains invited until a fresh reply.

Advance `people.activity_since` in UTC only when Onboard again queues
a repeat invitation. Earlier activity no longer counts toward Active.
Leave the cutoff unchanged if no repeat is queued.

After a response, activity timestamps determine active or inactive status.
Otherwise any success means invited. Only a nonempty set of failures
with no other outcomes means failed.

## User deletion

Return success only after synchronous Jarvis cleanup completes. Remove
the user's stored LibreChat IDs and mappings from Jarvis. Leave LibreChat
accounts, conversations and files untouched. Members of configured groups
are eligible for fresh discovery and onboarding on the next sync.

Mining page receipts and scrapers can carry an optional `uid` for cleanup.
A missing UID does not establish ownership.

## Imported content and retention

Use `search_conversations` for keyword searches and paginated chronological
reviews over a time range. Check current owner and source authorization on
every read. Use storage time so reviews include late imports.

Store originals in private RustFS separately from durable personal files
and task state. Elasticsearch holds searchable content, source identity,
owner grants, the object key, storage time and the same expiry instant as
the original. BE reconciles partial writes, revocations, deletions and
expiry across both stores. `JARVIS_RECORD_RETENTION_DAYS` is a positive
integer defaulting to 90 and applies only to new imports.

MongoDB holds operational state, including credentials, grants, collector
checkpoints and mining page hashes for deduplication. Keep imported content,
per-message ingestion receipts, source metadata and object keys out of
MongoDB. The organization’s `analytics.record_clock` orders writes and
review cutoffs. The owner's `onboarding.expired_records_through` tracks
coverage lost to expiry. Both are aggregate UTC BSON dates.

## Index ownership

Call the functions in `jarvis_common.indexes` at the original consumer
startup points. BE uses api_indexes, credential_indexes when Jibre is
configured and onboarding_indexes. GS needs no index setup.
Worker reconciliation uses full indexes on enrollments by organization
and ID and on people by organization, source and expiry. The partial
invitation index covers only enrollments with pending invitations.
API startup also indexes `(org, skills_due)` on enrollments with a
`skills_due` field for the native skill push worker.
API startup indexes service discovery by organization and platform.
A unique index on organization, platform and identity applies only
to documents with an identity. Configuration cleanup uses `config_id`
indexes on `dm_channels`, `invited_rooms`, `group_events` and `channel_inbox`.
Importing the package performs no database operations.

## Mattermost actions

Store `MattermostAction` documents in `actions`. Use the token digest as
the string `_id` and keep the raw token out of storage. Bind the action to
`org_id`, normalized `email`, the service ID in `configuration`, native `user_id`,
`channel_id`, `post_id` and `skill_name`. These fields are strings.
Store `created_at` as a UTC BSON Date. The connector can extend
`MattermostAction` with additional binding fields.

## Telegram onboarding buttons

BE owns the actions. The connector needs only its existing read access
to service credentials. It receives `callback_query` updates through long
polling and acknowledges them with `answerCallbackQuery`.

Store one `TelegramKeyboard` in `telegram_keyboards` per welcome with skills.
Use the digest of a random keyboard ID as `_id`. Store `org`, `config_id`,
Jarvis `uid`, the bot and activation digest in `account`, and the Telegram
user ID digest in `peer`. Encrypt the ordered remaining skill names and
tokens in `buttons`. Advance `version` when consuming a button. Bind
`message_id` to the digest of the final message ID returned by Telegram.
Reject clicks until that binding exists.

BE API startup creates the TTL index on the UTC BSON date `expires` and
cleanup indexes on `(org, uid, config_id)` and `(org, config_id)`. Check
expiry on each click even if MongoDB has yet to remove the document.

Use opaque `callback_data`. Check the 24-hour expiry, organization,
configuration, bot, Telegram user, current Jarvis binding, private chat
and exact welcome message before consuming an action. Invalid, expired
or duplicate clicks must leave other actions untouched. Atomically
consume the selected action and submit its stored skill name once as
the verified user's ordinary reply. Never use callback text as input
or add a command prefix.

Update the original welcome using the remaining buttons in their
original order. Prevent stale edits from restoring consumed buttons.
Clear the keyboard when no buttons remain.

## Connector credentials in MongoDB

BE reads `CONNECTOR_CREDENTIAL_KEYS` as a JSON object mapping each enabled
platform, including email, to a distinct random secret of at least 32 ASCII
characters. Give each connector's orchestration runtime only its own `CREDENTIAL_KEY` and a
`MONGO_URL` with find permission on `jarvis.connector_credentials`.
These keys encrypt data at rest. Keep them out of headers, requests and
logs. Connectors do not receive the global encryption key.

BE uses `jarvis_common.connector_credentials.seal(platform, credential_id, key, secret)`.
Only the trusted `jarvis_common.sessions` broker reads MongoDB and opens
grants in connector runtimes. Keep database access and encryption keys
out of protocol adapters. HKDF-SHA256
derives a Fernet key bound to the version, platform and credential ID.
Store the string ID as `_id` and BSON binary as `ciphertext`. Look up the
exact ID and discard stale secrets on any failure.

For service credentials, store the selected ID on `ChannelService`. Keep
IDs distinct per configuration and replace or remove old records on
updates, deletion and key rotation. Teams projects only the service
password and Telegram only the bot token. On configuration fetch, BE issues
or refreshes the sealed service record with UTC BSON `expires_at` 60 seconds
after issuance. Service records omit `uid` entirely.

When establishing a session from fresh configuration, promptly call
`jarvis_common.sessions.service_credential(platform, credential_id)` or
await `jarvis_common.sessions.service_credential_async(platform, credential_id)`.
Both return a native secret string. Each lookup checks expiry and rejects
owner grants. The broker caches only the MongoDB client. On failure, stop
session setup and obtain fresh configuration before trying again.

Every Slack service requires both a bot token (`xoxb-`) and a Socket Mode
app token (`xapp-` with `connections:write`). Keep both in encrypted settings.
On edit, retain an omitted token and reject attempts to clear either one.
A configuration missing either token cannot run until corrected.

Publish separate encrypted credential records. The Slack worker requires
both references in `SlackServiceCredentials`, `credential_id` for the bot
and `app_credential_id` for the app. BE derives the app reference from
the bot reference stored on `ChannelService`. Revoke both records on
rotation or removal. Keep personal send credentials separate.

For each personal send, service email send through `/send` or worker claim,
BE generates a fresh random ID,
seals the JSON payload and adds `org`, `uid` and UTC BSON `expires_at`
60 seconds after issuance. Delete records by organization and UID during
user cleanup. API startup indexes those fields and creates a zero-delay
TTL index on `expires_at`. The broker checks expiry on every lookup because
MongoDB can remove expired rows later.

Mining claims at `POST /api/v1/workers/{platform}/claim` and service email
outbound claims return `credential_id` in place of plaintext secrets.
Keep job IDs, leases and outcome handling unchanged. Call
`jarvis_common.sessions.claim_credentials(platform, job)` to resolve the
encrypted JSON containing exactly `job_id` and `credentials`. The helper
checks the job ID and mining owner and returns the credentials dictionary.
Outbound SMTP claims omit `user_id` but still require an owner grant. Email returns
only `password` for the applicable job. Never reuse a stale credential,
log a secret or repeat an uncertain send.
