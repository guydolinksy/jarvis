# Jabber service

The connector sends messages only from a dedicated service account configured in
Settings. Never configure a personal account. Cisco routing can change
when another client signs in. Alfred handles personal history imports locally.
Run exactly one replica with Recreate. One persistent XMPP session handles
explicit sends and optional inbound chats for the dedicated account. The service
refreshes settings every 15 seconds and reconnects after disconnect or changes.
It does not log in as a person, start agents or automatically answer messages.

## Deployment

Build the Jabber image from this directory and enable `jabber.enabled`.
In Kubernetes, ingress terminates public HTTPS. Internal API calls use
private Kubernetes Service DNS over HTTP by default. The connector requires
no service certificate or manual HTTP opt-in.

Helm and Compose supply the following settings.

- `JARVIS_URL` is the internal backend API origin.
  Both HTTP and HTTPS are accepted directly. Paths, credentials, queries,
  fragments and wildcards are rejected.
- `JABBER_SEARCH_JID` names the trusted XMPP directory service domain, such as `search.example.org`.
- `JABBER_CONFIG_TOKEN` authenticates the service to the internal configuration API.
- `JABBER_MCP_TOKEN` authenticates the backend proxy to this service.

Use distinct random ASCII tokens of at least 32 characters without whitespace.
Supply them through a Secret shared with the backend. Keep credentials out of
model context, logs and Helm values. Redirects are disabled. For an explicitly
configured HTTPS API, certificate verification remains enabled and
`SSL_CERT_FILE` can supply a private CA bundle.

Restrict TCP 8000 to the backend. Use TCP readiness and no public
ingress for Jabber. The backend uses the deployment-provided `JABBER_MCP_URL`
ending in `/mcp` and checks administrator privileges before proxying requests.
Limit egress to DNS, the configured backend API and approved XMPP hosts.
The backend checks `JABBER_HOSTS` before returning credentials.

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
Compose supplies the private gateway origin.

## Send contract

Use stateless Streamable HTTP POST `/mcp` with bearer authentication, JSON
content type and Accept covering application/json and text/event-stream.
Browser Origin headers are rejected. The administrator tool is `send_jabber_message`.
It takes a bare Jabber address in `recipient`, a nonblank string in `text` and
an optional `thread` that defaults to `onboarding`.

Each explicit call fetches `GET /api/v1/internal/jabber` with the configuration
token. The backend returns the enabled service account's `jid`, `host`, `password`,
`enabled` and `allowed_recipients`. An empty list denies all sends. Only exact
bare JIDs after XMPP normalization are accepted. The service checks the bound
identity and configured transport before submitting one chat stanza. Submission does
not confirm delivery. Never replay a send automatically.

The backend also calls the private `send_onboarding_email` tool with
`email`, `text`, `instance` and `account`. It works with receiving disabled.
The connector checks the configured Cisco host and bound service JID,
looks up the email again and checks the current recipient allowlist.
No prior direct message, user session or Chat account is required.

## Directory requirements

Set `workloads.jabber.env.JABBER_SEARCH_JID` to a trusted XEP-0055 service
that accepts legacy email queries over the existing TLS session. It must
return complete results with administrator-verified, unique primary mail
and bare JIDs. Never use a public search service or editable profile data.
The service receives verified addresses from the organization’s directory. Missing
configuration, plaintext, unsupported searches or ambiguous results prevent
identity-based routing and invitations. Data-form-only services need an adapter.

At connection and every minute, the connector reads `directory` entries
(`uid`, `email`) from the internal settings response. It accepts only one
exact case-insensitive email result in the service account domain. Duplicate
UIDs, emails and JIDs are excluded. It posts the full set of `uid` and
`member_id` pairs with revision, instance and account to
`/api/v1/internal/jabber/identities` and uses the returned settings.
This includes room members even if they never sent a direct message.
Only verified senders can forward messages. Full room affiliations still
go to the backend for membership and eligibility checks.

## Invited group chats

In Settings, open Jabber, enable receiving and enter the exact trusted
Cisco XMPP room service domains. The backend stores `muc_domains` as an array of
strings in MongoDB. Use domains dedicated to rooms. Subdomains require their
own entries. An empty or missing list disables all group joins.

The connector reads this list only from `GET /api/v1/internal/jabber`. On
the next settings refresh, a change stops the room workers and reconnects
the service. Removed domains cannot rejoin from saved channels or invitations.
No Helm update or deployment restart is required.

The connector rejects outbound onboarding to those domains. The backend can
request a direct onboarding send even with receiving disabled. An invitation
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

The backend applies each member's preference at discovery. Opt-out starts a new
room active by default. Opt-in starts it inactive. Later policy changes leave
saved choices intact. In Settings, users can search chats, toggle one or
select several and use Enable all or Disable all. Direct chats are separate.

The backend checks every member's current eligibility independently, including
the sender. It routes to each active, verified onboarded member once, with
separate history per person and room, their prompt and their LiteLLM key.
The sender need not be onboarded. No role grants extra access. Discovery
alone creates no Chat conversation and routing sends no reply to Cisco.

## Receiving direct chats

Receiving defaults to off. Choose a monitored group or leave `group_id`
empty to require a unique eligible group. The backend checks membership freshness
and returns `allowed_senders` and activation times for verified direct routes.
The connector checks each sender against its directory snapshot as well.
The outbound `allowed_recipients` list does not authorize incoming messages.

With receiving enabled and eligible senders present, the service announces
presence and processes live direct chats. The direct-message path skips room traffic, echoes,
unknown senders and messages addressed to other accounts.

Where XEP-0313 is available, the service reads its own archive on connection
and every minute. It requires a server delay timestamp within both activation
windows. Delayed live messages also respect those cutoffs. A live message
without a delay is treated as current. Without archive support, messages lost
during downtime or buffer overflow cannot be recovered by this connector.

The connector forwards the original thread (or null) and text to the backend.
The backend keeps separate Chat history for each channel, even when the
same OIDC user owns several channels. A new channel starts with fresh context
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
- On the first authorized message in an unmapped channel, the backend creates
  a new Chat conversation for that owner and persists the mapping once.
  A deterministic conversation ID and unique mapping keep concurrent first
  deliveries, retries and restarts on the same chat.
- An unverified sender cannot open a chat or use an existing mapping.

Threads are metadata and `/new` is ordinary text. Neither changes the destination.
Activation times come from verified service and directory eligibility, so
discovering a channel later does not exclude its first eligible message.

Both POST routes below use the configured API origin and config bearer under
`/api/v1/internal/jabber`.

- `/inbound` receives revision, instance, channel_type D, channel_id, both members, sender, message_id, text and thread. The backend
  acknowledges accepted or duplicate messages. IDs hash the account, sender
  and service stanza ID or archive UID. Live messages lacking that ID use
  origin or message ID, then a five-second text and thread bucket. Without a
  shared identifier, live and archive copies may differ. Identical ID-less
  live replies in one bucket may collapse.
- `/cursor` receives revision, previous and cursor after the page is processed.
  Unapproved or invalid messages (403 or 422) are skipped. Transport failures,
  408, 429 and server errors retry the same payload with backoff. A conflict
  forces a settings refresh. Buffered events never move to a new revision.
