# Jabber service

The connector sends messages only from a dedicated service account configured in
Settings. Never configure a personal account. Cisco routing can change
when another client signs in. Alfred handles personal history imports locally.
Run exactly one replica with Recreate. In admin settings, add a separate
configuration for each dedicated account. Several accounts can use the same
Cisco server. Each has its own XMPP session, credentials, directory bindings,
room workers, archive cursor and send permissions.
It does not log in as a person or start agents. It returns completed assistant
answers and safe generation errors to Cisco. Unmatched walk-ins receive the
configured or default error directly.

## Account selection

Every 15 seconds the connector reads `GET /api/v1/internal/jabber/configs`
with its configuration bearer. Each saved entry supplies a stable opaque
`config_id` and an admin settings revision. Saving an account activates sending and receiving.
Changed entries reconnect independently. Removing an account stops its session.
If discovery fails, sessions close until a valid list is available.

Each account uses a separate HTTP client with `X-Jarvis-Config-Id` on
settings, identity publication, room discovery, inbound and cursor requests.
Those operations use the route revision from settings or identity publication.
The native Cisco instance remains the host. The backend supplies the same
header on every MCP request, including invitations and explicit sends.
Missing, duplicate, malformed or unknown IDs are rejected. The connector
does not select an account by host or fall back to another session.

## Deployment

Build from the repository root with `docker build -f jabber/Dockerfile .`
to include `common/`. Enable `jabber.enabled` in Helm.
In Kubernetes, ingress terminates public HTTPS. Internal API calls use
private Kubernetes Service DNS over HTTP by default. The connector requires
no service certificate or manual HTTP opt-in.

Supply these settings in Helm or Compose.

- `JARVIS_URL` is the internal backend API origin.
  Both HTTP and HTTPS are accepted directly. Paths, credentials, queries,
  fragments and wildcards are rejected.
- Optional `JARVIS_CA_FILE` points to a readable PEM file mounted by the
  parent chart. Include one or more private CA or self-signed certificates
  for the site. Both XMPP TLS modes and backend HTTPS trust these in
  addition to system roots and still verify hostnames. Leave the variable
  unset for system trust alone. An unreadable or invalid bundle prevents
  startup. Restart the connector after replacing the bundle.
- `MONGO_URL` is a MongoDB URI supplied through a Secret. Grant only
  `find` on `jarvis.connector_credentials`.
- `JABBER_CONFIG_TOKEN` authenticates the service to the internal configuration API.
- `JABBER_MCP_TOKEN` authenticates the backend proxy to this service.

Use distinct random ASCII tokens of at least 32 characters without whitespace.
Supply them through a Secret shared with the backend. Keep credentials out of
model context, logs and Helm values. Redirects are disabled. For an explicitly
configured HTTPS API, certificate verification remains enabled and
`SSL_CERT_FILE` can supply additional roots for the backend alone.

Restrict TCP 8000 to the backend. Use TCP readiness and no public
ingress for Jabber. The backend uses the deployment-provided `JABBER_MCP_URL`
ending in `/mcp` and checks administrator privileges before proxying requests.
Limit egress to DNS, MongoDB, the backend API and approved XMPP hosts.
Enter each server’s fully qualified DNS name in admin settings.
The connector resolves the DNS name before each connection, rejects unsafe
answers including loopback, link-local and metadata addresses, and connects
to the first validated address. Private LAN addresses are supported.
The service JID remains the XMPP identity for certificate verification.

After every settings or identities response, the connector looks up the
dedicated account by `_id = credential_id` in `jarvis.connector_credentials`.
The shared `open_credential` helper decrypts the password using the Jabber
configuration token, platform and credential ID. Keep the global encryption
key on the backend. A missing or invalid credential or database failure
denies the send or ends the session on refresh. There is no cached fallback.
Rotate the configuration token together with the backend projection.

## Cisco transport

In Jabber settings, choose `xmpp_transport` and `xmpp_port` (1–65535).
Existing configurations default to `starttls` on port 5222. Set the port
to the listener configured on the Cisco server and allow that port in the
deployment's network policy.

- `starttls` upgrades the XMPP stream to verified TLS before authentication.
- `direct_tls` connects with verified TLS from the first byte.
- `plaintext` uses unencrypted XMPP if the server permits it.

TLS modes use the system CA bundle and never fall back to plaintext.
Changing the mode or port reconnects the service on settings refresh.
Cisco uses native XMPP over TCP. HTTP and HTTPS apply to the backend API.
Unencrypted connections can expose messages and credentials on the network.

## Local Compose

Open the app at `/` and Chat at `/chat` on the configured gateway.
Compose supplies the private gateway origin. The connector polls the backend
every 15 seconds. It makes no XMPP connection until an administrator saves
an account in Jabber settings.

## Send contract

Use stateless Streamable HTTP POST `/mcp` with bearer authentication, JSON
content type and Accept covering application/json and text/event-stream.
Browser Origin headers are rejected. The administrator tool is `send_jabber_message`.
It takes a bare Jabber address in `recipient`, a nonblank string in `text` and
an optional `thread` that defaults to `onboarding`.

Each explicit call fetches `GET /api/v1/internal/jabber` with the configuration
token. The backend returns the selected service account's `jid`, `host`, `credential_id`,
and `allowed_recipients`. An empty list denies all sends. Only exact
bare JIDs after XMPP normalization are accepted. The service checks the bound
identity and configured transport before submitting one chat stanza. Submission does
not confirm delivery. Never replay a send automatically.

The backend also calls the private `send_onboarding_email` tool with
`email`, `text`, `skills`, `instance` and `account`. The required `skills` array
contains ordered objects with string fields `name` and `message`. Jabber sends
the raw cohort text followed by one plain `name - message` line per skill
in the supplied order. Line breaks within skill fields become spaces.
Use an empty array for text alone or blank text for skills alone. If both
are empty, the tool returns `failure` without sending. Jabber adds no URL,
suggested connections, bullets or actions.
The connector checks the configured Cisco host and bound service JID,
looks up the email again and checks the current recipient allowlist.
No prior direct message, user session or Chat account is required.

For onboarding, the MCP tool returns `success` as soon as Slixmpp's
`message.send()` returns normally, even if the stanza is still queued
locally. The connector waits for neither server nor recipient acknowledgment.
A missing or ambiguous recipient, denied send, or immediate send exception
returns `failure`. A later disconnect or bounce can prevent delivery after
success. Never retry automatically. The backend associates each result with
the current Jabber invitation job.

## Directory requirements

In Jabber admin settings, set `search_jid` to the trusted XEP-0055 service
domain, such as `search.example.org`, without a username or resource.
Changing or clearing the domain reconnects Jabber on the next settings
refresh and rebuilds the identity snapshot. No deployment restart is needed.
The service must accept legacy email queries over the existing TLS session. It must
return complete results with unique primary mail and bare JIDs. Restrict
who can set account email addresses. A user who can assign another person's
email to their XMPP or OIDC account could impersonate that person during
initial matching. No email verification flag or custom claim is required.
Missing configuration, plaintext, unsupported searches or ambiguous results prevent
identity-based routing and invitations. Data-form-only services need an adapter.

At connection and every minute, the connector reads `directory` entries
(`uid`, `email`) from the internal settings response. It accepts only one
matching XMPP account in the service account domain for exactly one current
LDAP user in the organization. Both email values are trimmed and casefolded.
The backend supplies an opaque UID derived from the organization and
normalized email using the shared `ldap_uid` function. A change to the
normalized address creates a new identity. Changing the sign-in provider
alone leaves the UID unchanged. Duplicate
UIDs, emails and JIDs are excluded. It posts the full set of `uid` and
`member_id` pairs with revision, instance and account to
`/api/v1/internal/jabber/identities` and uses the returned settings.
Verified first direct messages can also reach the backend before publication.
Jabber rejects changes of UID for an accepted instance and bare JID during
the configuration worker’s lifetime, including after reconnects. The backend must enforce
this binding durably and reject conflicts on publication.

A changed email must never silently transfer a bare JID to the new identity.
Reusing an email address within the organization produces the same UID and
can give a new mailbox owner access to the previous user's identity. Avoid
recycling addresses and review conflicting bindings before enabling access.

Directory matching includes room members who have never sent a direct message.
Only verified senders can forward messages. Full room affiliations still
go to the backend for membership and eligibility checks.

## Invited group chats

In Settings, open Jabber and enter the exact trusted
Cisco XMPP room service domains. The backend stores `muc_domains` as an array of
strings in MongoDB. Use domains dedicated to rooms. Subdomains require their
own entries. An empty or missing list disables all group joins.

The connector reads this list only from `GET /api/v1/internal/jabber`. On
the next settings refresh, a change stops the room workers and reconnects
the service. Removed domains cannot rejoin from saved channels or invitations.
No Helm update or deployment restart is required.

The connector rejects outbound onboarding to those domains. The backend can
request a direct onboarding send. An invitation
authorizes routing only. Personal imports still use Alfred.

The dedicated account accepts server-mediated XEP-0045 invitations from
these domains and rejoins the backend's `group_channels` on reconnect. Rooms
must be members-only and nonanonymous. The service needs permission to query
the complete member, admin and owner affiliation lists and see real occupant
JIDs. A nickname or list of online occupants cannot establish membership.
Only messages received after membership discovery are eligible. The connector
skips unverifiable rooms, anonymous senders, delayed history,
echoes and messages without a stable ID. It only receives live room messages.
Messages during downtime or queue overflow may be lost.

The connector registers the room's bare JID, name and full membership at
`/api/v1/internal/jabber/channels`. It refreshes membership every two minutes
and before forwarding each message. Membership changes go to discovery
first. Loss of access reports an empty membership. Each message produces
one logical `/inbound` event with the Cisco instance, actual room, sender,
membership including the service account, UTC receipt time, text, optional thread and
stable ID. Transient retries reuse the ID and stop if membership changes.

Set `REQUIRE_OPT_IN_CHANNELS` to a JSON array of bare room JIDs, for example
`["town-square@conference.example.org","social@conference.example.org"]`.
The default is `[]`. Use the full room address without a nickname or resource.
The connector reads the list at startup and compares normalized bare JIDs
across all configured accounts. Invalid lists prevent startup.

Only group `/channels` requests include `require_opt_in`. Listed rooms send
`true` and start inactive for each new member until they opt in. Other rooms
send `false` and follow the member's usual preference. Opt-out starts a new
room active by default. Opt-in starts it inactive. Later policy changes leave
saved choices intact. In Settings, users can search chats, toggle one or
select several and use Enable all or Disable all. Direct chats are separate.

The backend checks every member's current eligibility independently, including
the sender. It routes to each active, verified onboarded member once, with
separate history per person and room, their prompt and their LiteLLM key.
The sender need not be onboarded. No role grants extra access. Discovery
alone creates no Chat conversation. Rooms are inbound only. Every eligible
member, including the original sender, receives their own result privately.

## Interactive replies

Each active session polls `POST /api/v1/internal/jabber/replies/claim` with
the configuration bearer, `X-Jarvis-Config-Id` and `{"revision":"…"}`.
A 204 means no work and 409 triggers a settings refresh. A 200 consumes
one job. A one-to-one reply contains `id`, `channel_id`, `channel_type`, `sender`, `message_id`,
nullable `thread` and `text`. The backend authorizes the sender and supplies
the completed answer or a safe error, including rate-limit errors (HTTP 429),
only for the exact turn triggered by a verified connector message. LibreChat
UI turns are excluded by the backend. Jabber does not read Chat history.

Jabber rechecks the directory binding, settings and bound account. A DM
must have channel type `D` and target the sender’s bare JID on the original
configuration. Jabber rejects room targets and group reply jobs.
The connector sends one plain XMPP body in the original thread, without
mention markup. It truncates bodies over 4,000 characters with an ellipsis.
Service echoes are ignored. Direct replies have no `kind` field and use the
same result endpoint as private jobs. A reply never opens a replacement chat.

### Private group results

The backend routes each eligible member’s result, including the sender’s,
to their primary connection. Users can change it in My Connections. If the
primary becomes definitively unreachable, the backend clears it. Without a
primary, the backend uses all eligible onboarding routes for private DMs.
The next verified user DM sets the primary.

A `kind: "private"` claim carries `id`, `email`, nullable `recipient`, `text`
and an optional `channel_id`. With a pinned channel, Jabber sends only to
that bare JID. Any supplied recipient must match it exactly. The current
service account’s archive must confirm an existing inbound DM from that peer.
A missing archive record, null pin or conflicting binding gives `unknown`.
Jabber never substitutes another address or creates a replacement chat.

Only claims without `channel_id` use onboarding recipient resolution.
Both paths check the verified directory snapshot, current email binding,
service account and recipient allowlist. The message is a plain DM without
a room, thread or onboarding content.

Direct, private and verification jobs report `revision` and `status` to
`POST /api/v1/internal/jabber/replies/{id}/result` with the same bearer and
configuration header. Direct and private sends request a delivery receipt
(XEP-0184). A matching receipt from the target peer gives `success`.
An authoritative empty directory search or a correlated permanent server
rejection for a missing bare-JID destination gives `unreachable`. Only a
permanent server `item-not-found` for the exact direct or pinned DM adds
`reason: "chat_not_found"`. The backend can then clear the affected primary
and use eligible default DMs. A missing directory peer or unpinned destination
omits the reason and excludes that destination. Read-only Jabber verification
cannot establish chat deletion from an empty archive. A missing
original message, ambiguous error, unsupported receipts or no confirmation
within five seconds gives `unknown`. No uncertain send is repeated.

### Edited connections

Credential rotation reconnects the saved configuration with the backend’s
existing archive cursor and read cutoffs. An edit alone does not clear a
primary or trigger provider validation, a test send or a continuity check. On the next message after a server
or service account change, the backend can issue a `kind: "verify"` job
with `id`, `channel_id`, `recipient`, `email` and nullable `message_id`.
Verification never sends a message or creates a chat. For legacy jobs with
a null `channel_id`, a successful verification returns the confirmed bare
peer JID as `channel_id` for the backend to compare with its saved digest.

Jabber requires the same bare peer JID as the DM channel, a unique current
email binding, an authorized recipient and the current bound service account.
It queries up to 50 recent peer archive entries separately from ingestion.
Success requires a direct message from the peer to that account and, when
supplied, the matching account-scoped message digest. This read neither
advances the cursor nor replays history. Missing archive support, a missing
anchor, an unverifiable identifier or a conflicting binding gives `unknown`.
Only a confirmed empty directory search can report `unreachable`.

## Receiving direct chats

Each connected account announces presence and
receives direct messages even with no known senders or configured rooms.
The connector excludes room traffic, echoes, other domains and messages
addressed to other accounts. The outbound allowlist does not authorize DMs.

Known senders use their verified directory email. For a new sender, the
trusted XEP-0055 service must also support a legacy `nick` query using the
JID localpart. Its single result must contain the exact sender bare JID and
a primary email. A second search by that email must return only the same
JID. The connector never infers an email from the JID or message. Ambiguous
matches and unsupported searches cannot establish a walk-in identity.

The backend checks bindings and records verified DMs before LibreChat is
ready. For a new walk-in it starts onboarding with the matching cohort
of lowest priority number. Direct verification grants no room
access. Invited users can reply before their LibreChat account is bound.

If no cohort matches, each newly accepted direct message response can include
`walk_in_error`. The receiving account submits the nonblank text unchanged
to the verified sender in that DM before advancing the archive cursor.
Duplicates and rooms produce no reply. An uncertain send is never retried.

Where XEP-0313 is available, the service reads its own archive on connection
and every minute. Archived messages require a server delay timestamp.
Delayed messages respect the receiving start and the backend's sender
cutoff, which accounts for earlier invitations. Unknown senders use the
receiving start. Live messages without a delay use UTC receipt time.
Without archive support, downtime or buffer overflow can lose messages.

The connector forwards the original thread (or null) and text to the backend.
The backend keeps separate Chat history for each channel, even when the
same LDAP user owns several channels. A new channel starts with fresh context
unless it has an explicit onboarding mapping. The backend never copies history
from another channel just because the owner matches.

For Jabber, the channel ID is the sender's bare JID within the configured
Cisco instance and service account. Reopening that DM, switching
devices or changing the XMPP thread keeps the same channel and history
while the owner remains the same. Jabber supplies no separate channel ID
for a second chat window between the same two bare JIDs.

### When a chat opens

Discovering an eligible JID or advancing an archive cursor creates no chat.
The connector submits only eligible messages with nonblank text. The backend
rechecks authorization before accepting a message from a verified sender.

- If the channel already has a mapping, the backend uses it. This preserves replies
  to explicitly mapped onboarding conversations.
- Once the owner is ready, the first authorized message in an unmapped channel creates
  a new Chat conversation for that owner and persists the mapping once.
  A deterministic conversation ID and unique mapping keep concurrent first
  deliveries, retries and restarts on the same chat.
- An unverified sender cannot open a chat or use an existing mapping.

Threads are metadata and `/new` is ordinary text. Neither changes the destination.
Activation times come from verified service and directory eligibility, so
discovering a channel later does not exclude its first eligible message.

Both POST routes below use the configured API origin and config bearer under
`/api/v1/internal/jabber`.

- `/inbound` receives revision, instance, channel_type D, channel_id, both members, sender, verified_email, UTC occurred_at, message_id, text and thread. The backend
  acknowledges accepted or duplicate messages. IDs hash the account, sender
  and service stanza ID or archive UID. Live messages lacking that ID use
  origin or message ID, then a five-second text and thread bucket. Without a
  shared identifier, live and archive copies may differ. Identical ID-less
  live replies in one bucket may collapse.
- `/cursor` receives revision, previous and cursor after the page is processed.
  Unapproved or invalid messages (403 or 422) are skipped. Transport failures,
  408, 429 and server errors retry the same payload with backoff. A conflict
  forces a settings refresh. Buffered events never move to a new revision.
