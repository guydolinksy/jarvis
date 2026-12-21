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

Scope onboarding, invitations and delivery by organization and the UID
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
start onboarding when a cohort matches. Use the same organization and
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
matching concrete group IDs. Default (`null`) applies only to replies to
new verified walk-in DMs. It triggers no LDAP query and grants no membership or access.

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

`GET /api/v1/internal/{platform}/configs` lists all configured accounts as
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
Store encrypted email for proactive invitations and encrypted recipient
for explicit native sends. A connector must reject
missing or ambiguous matches. An invitation grants no inbound access.

ChannelRoute stores the connector's encrypted identities snapshot and
its BSON datetime expiry in identities_until. Require a fresh snapshot
for inbound routing, scoped to service instance, account and revision.
Only the connector resolves a directory email to a native member ID.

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
eligible Mattermost, Teams, Jabber and Slack configurations. The user's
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

Saving changed connection settings records `pending_edit` inside encrypted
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

BE sends Slack, Jabber, Mattermost and Teams the same invitation content.
`text` contains the raw cohort message. `skills` is an ordered array of
`{"name": "...", "message": "..."}` objects, empty when none qualify.
Each connector renders the text followed by the skills in the supplied
order. Neither BE nor the connectors append a sign-in URL or suggested
connections. Only Mattermost renders bullets and native action buttons.

`enrollments.pending_invitation` snapshots only the encrypted
`onboarding_message`. Keep `enrollments.suggestions` for the separate
LibreChat greeting. For proactive invitations, encrypt the complete
`InvitationBody` object in `onboarding_outbox.body`. Explicit native
recipient sends still encrypt a plain string in that field.

### Skill access and onboarding

Saving a skill activates it for its allowed groups. The admin editor uses
a group dropdown and a table with one row per selected group. Skill
requests and responses contain 1–100 unique group IDs in `groups`, each
represented by an object with `group_id`, `show_in_onboarding` and
`onboarding_message`. Skills have no publication switch or skill-wide
onboarding fields. Default (`null`) cannot grant access.

In `resource_catalog`, use the generated `_id` as the resource ID. Store
`kind` and the list of allowed group IDs in `groups` for indexed access
checks. Omit `enabled` for skills. Encrypt `ResourceContent` in `content`,
including kind, name, description, the `skills.md` body and the per-group
rows in `skill_groups`. Derive the indexed IDs from those same rows.

Require a nonblank message for each group with onboarding turned on.
For each skill, consider only current memberships with
`show_in_onboarding=true` whose concrete group ID appears explicitly in
at least one cohort. Default (`null`) cannot qualify a group. Omit the
skill from the message list if no group qualifies.

Each eligible group takes the lowest numeric priority of the cohorts
that list it. Choose one message per skill from the group with the lowest
number. Sort the selected messages by their winning groups' priorities,
lowest first. Equal priorities have no tie-breaker for selection or ordering.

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
A missing UID does not establish ownership. A record's `purging` list
identifies users awaiting search index refresh and never grants access.

## Index ownership

Call the functions in `jarvis_common.indexes` at the original consumer
startup points. BE uses api_indexes, credential_indexes when Jibre is
configured, onboarding_indexes and ingestion_indexes. GS needs no index setup.
Worker reconciliation uses full indexes on enrollments by organization
and ID and on people by organization, source and expiry. The partial
invitation index covers only enrollments with pending invitations.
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

## Dedicated connector service credentials

Build connectors from the repository root and install ./common including
its cryptography dependency. BE calls jarvis_common.connector_credentials.seal(
platform, credential_id, bearer, secret) with strings and writes the resulting
ConnectorCredential to jarvis.connector_credentials. Its string _id is the
credential_id and ciphertext is BSON binary. Store the optional credential_id
on the selected ChannelService. Keep credential IDs distinct across
configurations. Replace or remove the previous projection atomically with
service updates, deletion and bearer rotation.

For Teams, store the dedicated username and password in encrypted service
settings supplied through the admin UI. Publish only the password in the
encrypted credential document. Both `seal` and `open_credential` use
platform `teams` and the configuration bearer `TEAMS_CONFIG_TOKEN`.
Reserve `TEAMS_MCP_TOKEN` for MCP authentication. Teams has no personal
ingestion credentials.

After each configuration or identities response, use MONGO_URL with only
find permission on jarvis.connector_credentials. Fetch by the returned
credential_id using the default _id index. Call
`open_credential(platform, credential_id, bearer, document)` with the exact
configuration bearer. On lookup failure or ValueError, stop using the
credential and discard stale secrets. Never log credentials or send service
secrets in metadata.

Use a distinct high-entropy bearer per platform. HKDF-SHA256 derives a
Fernet key from that bearer with a versioned platform and ID context.
Connectors need no global encryption key. Anyone with the bearer and
matching document can recover the secret. Keep existing authorization
and policy checks in place.
