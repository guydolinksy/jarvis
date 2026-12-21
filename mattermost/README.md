# Mattermost connector

Run one replica as UID/GID 10001. Build from the repository root with
`docker build -f mattermost/Dockerfile .` to include the shared Python package.
Set `JARVIS_WORKER_TOKEN` from the Mattermost worker Secret and supply
`MONGO_URL` from a Secret with only the MongoDB `find` privilege on
`jarvis.connector_credentials`. Restrict egress to MongoDB, the private backend
and the approved Mattermost sites. Redirects are disabled. The only incoming
route is the skill button callback described below.

One worker process serves multiple sites and multiple dedicated accounts on
the same site. Saving an account in the management app activates both sending
and receiving. Removing the account stops both. The Helm deployment switch
and individual chat preferences remain separate.
Every ten seconds the worker requests `GET /api/v1/internal/mattermost/configs`
and reconciles all saved configuration IDs and revisions. A removed or
changed configuration stops issuing new work. Its replacement waits for
in-flight operations to drain. Duplicate IDs are excluded. If discovery fails,
service polling pauses until the next successful list.

Each configuration has its own invitation, membership and delivery loops,
identity cache and locks. The worker sends `X-Jarvis-Config-Id` on every other
internal Mattermost request, including cursor updates, outbound claims, grants
and results. The native instance remains the site URL. The header is never
sent to Mattermost or the personal mining API. Invitations are pulled from
the backend. There is no incoming send endpoint.

For every configuration or identity sync response, the worker looks
up the dedicated service account's `credential_id` by MongoDB `_id`. The shared
helper opens the encrypted token using the Mattermost worker bearer, platform
and ID. No global encryption key is needed. Missing or invalid credentials stop
that operation until a subsequent poll. Personal ingestion still uses backend
leases and never reads this collection.

Open the management app at `/` and Chat at `/chat` on the configured gateway.
Public HTTPS terminates at ingress. Backend calls use HTTP over private
Service DNS in Kubernetes and directly at `http://be:8000` in Compose.

The deployment supplies `JARVIS_URL` for the backend. The connector uses the
configured Mattermost URL directly. HTTP exposes tokens and message content
in transit. Use trusted networks and restrict outbound access appropriately.

The parent chart can set `JARVIS_CA_FILE` to a mounted PEM bundle readable by
UID 10001. At startup the worker loads the configured certificates alongside
system roots in its TLS context, even when all URLs use HTTP. HTTPS connections
verify the server hostname. Leave the variable unset for system trust alone. If the
configured bundle cannot be loaded, startup fails. Restart the worker after
rotating the bundle.

In the management app, enter the public Mattermost site URL (including any
site path prefix, without `/api/v4`) and the dedicated service account token.
No preset Mattermost endpoint or setup script is required. Saving an edit changes only the configuration. The connector reads settings from
`/api/v1/internal/mattermost`, checks that the site matches the instance and
independently checks the immutable account ID against `/api/v4/users/me`.

For new local setups, enable the local site in the deployment and enter
`http://localhost:8080/local/mattermost`. Keep the saved URL for existing
installations. The full site path is part of the instance identity. Local
listeners must proxy both current and legacy paths directly, without redirects.

The public URL must reach the same site from the browser, backend and worker.
Use deployment DNS or gateway routing to preserve the hostname, port and path
inside containers. A browser's loopback address points to the container itself
when used by the worker. Never substitute a container address for the public
site identity or forward the token through a redirect.

Keep personal credentials separate. Choose a site-specific display name for the service
account. Mattermost shows that name alongside messages. Receiving, onboarding and personal mining run
independently. Inviting the service account never starts a mining job.

## Identity mapping

For directory matches the backend supplies a UID derived from the organization and normalized
email. The connector passes that UID through unchanged and uses the shared
email normalizer to trim whitespace and casefold addresses. Grant the dedicated account access to
`GET /users/email/{email}` and `GET /users/{id}`, including email visibility.
Both lookups must agree on the same active local human account. Duplicate
UIDs, addresses or member IDs, hidden email, bots and the service account
cannot establish a mapping. Email verification status is ignored. Anyone who
can self-assign another person’s email could impersonate them during initial
matching. Restrict email changes to trusted administrators or managed sign-in.

The worker refreshes every 60 seconds and on directory or service changes.
It submits UID and native ID pairs to `/identities` scoped by instance, service
account and revision. A transport failure aborts the snapshot. Only successful
responses populate the cache. A change to the normalized email creates a new
identity. The worker rejects reassignment of a native Mattermost account to a
different UID during the configuration worker’s lifetime. The backend enforces bindings across restarts.

Reusing an email address in the same organization produces the same UID. A
new holder could inherit access associated with the previous holder. Avoid
recycling addresses and review access and native bindings before reuse.

## Chat routing

The connector follows active local channels the service
account belongs to. Direct messages (D) require exactly the service and one
eligible peer. Reopening a DM continues the same conversation. Group messages
(G), private channels (P) and public channels (O) use group routing regardless
of size or creator. The connector does not join channels. Shared or remote
groups and groups with missing or invalid sharing flags are excluded.

A first DM can arrive before a directory entry or LibreChat binding exists.
For both walk-ins and invited users, the connector looks up the peer by native
ID and checks that the normalized email resolves back to that same ID. It
rejects conflicting or ambiguous directory matches. It sends `verified_email`
on direct `/channels` requests and repeats both lookups before each `/inbound`
submission. The email comes only from Mattermost profiles. Discovery alone
does not trigger onboarding. On receipt of a verified post, the backend records
activity and handles user creation, preset selection and onboarding. The worker
uses the service and channel cutoffs and advances the cursor only after an
accepted or duplicate response.

If the first accepted DM response includes a nonblank `walk_in_error` of up to
4,000 characters, the receiving account rechecks the peer and membership and
posts the exact text in that DM before advancing the cursor. Group posts and
duplicate responses cannot trigger walk-in errors. An uncertain send is not retried.

Discovery sends /channels the actual site, channel ID, name and full paginated
membership including the service account. Membership above 10,000, duplicate rows and
unverifiable snapshots block delivery. A separate refresh loop runs again
60 seconds after each pass. Lost access is reported with an empty membership.
The backend must fail closed if refresh takes longer than five minutes.

The connector reads `REQUIRE_OPT_IN_CHANNELS` at startup as a JSON array
of native channel names, defaulting to `[]`. Compose and Helm supply
`["town-square","off-topic"]` by default. Matching uses the exact channel
slug across sites and teams, independent of the display name. Only group
discovery sends `require_opt_in`. Matching groups start inactive even under
opt-out. Other groups follow the user's policy. Changing the list preserves
existing choices. Users can enable or disable individual or selected chats in
Settings. The connector rechecks the sender against the mapping before
forwarding a group post. Unmapped group senders are skipped. The full native roster
remains intact so the backend can evaluate each mapped member independently.
The backend maintains separate histories,
prompts and personal model credentials for each eligible user.

The worker applies the backend activation cutoff and checks current membership
again before forwarding text. A changed roster stops the pass until rediscovery.
There is one /inbound request per message, never one per recipient. The group
payload includes the sender, site, channel, full membership, original post ID
and UTC timestamp. Sender eligibility does not determine the audience. The backend
fans out to every eligible active member, including an eligible sender.
System, webhook, deleted, service-authored and attachment-only posts are skipped.
Polling cannot observe transient changes between snapshots.

Messages are processed oldest first. /cursor compares the previous checkpoint
and revision. The cursor retains up to 150 acknowledged IDs at the latest
millisecond. The backend must deduplicate stable message IDs on retries and timestamp
ties. A conflict triggers a fresh poll.

## Interactive replies

Every three seconds each account polls `POST /api/v1/internal/mattermost/replies/claim`
with the worker bearer, configuration header and current `revision`. HTTP 204
means empty. After HTTP 409 the next poll reloads the configuration. HTTP 200
consumes one reply. The worker never
retries an uncertain write.

The backend claims only the completed answer or safe error (including HTTP 429)
from the exact turn submitted for a verified connector message. Answers generated
directly in the LibreChat UI are never relayed. For a one-to-one message the worker
checks the original account, post, sender, two-person DM and any thread root.
It replies once in that DM, preserving the native `root_id` carried as `thread`.
Top-level replies stay top-level. The worker rejects group reply targets.
The service marks its own skill-name posts with `jarvis_skill` so a verified
button click can receive an answer in the same two-person DM. Polling skips
all posts from the service itself. The worker inserts a zero-width space after
each @ to prevent mentions and truncates long replies to 16,000 characters
including an ellipsis.

### Private group results

Every eligible member, including the original sender, receives their own group
result privately. No answer or generation error is posted in the group. The
backend uses the member’s primary Jarvis connection, set by verified activation
or selected in My Connections. Without a primary it uses all eligible onboarding
routes until the next verified user DM sets a primary.

A `kind: private` claim supplies an ID, normalized email, optional native peer
and plain reply text. When the claim includes `channel_id`, the worker requires
the exact saved DM, verified peer ID and email, and current service membership.
It cannot create or substitute another chat. A null or malformed channel ID
fails closed. Only claims without the field use onboarding resolution, including
one refresh for a missing mapping and a two-person DM check. Private results
never use a group channel, thread, welcome template or buttons.

Direct replies, private deliveries and continuity checks report the claim revision and status to
`POST /api/v1/internal/mattermost/replies/{id}/result`. Confirmed posts report
`success`. Only a definitively missing DM on a direct reply, pinned private
delivery or continuity check reports `unreachable` with
`reason: "chat_not_found"`. A confirmed missing or blocked peer reports
`unreachable` without a reason so the backend excludes that destination.
Ambiguous identity, changed authorization, generic HTTP failures,
deleted source posts, timeouts and unconfirmed writes report `unknown` and do
not authorize fallback. Direct replies use only the existing DM and never open
a replacement.

### Connection edits

Rotating credentials replaces the polling worker and retains backend read
positions and primary selection. Saving an edit triggers no provider validation,
test message or continuity job. Ordinary polling continues.

When settings contain `account_pending: true`, the worker uses its normal
`/api/v4/users/me` read to resolve the account. It validates every resolved
address and connects to a checked address with TLS hostname verification,
except for the two explicit local mock paths pinned to loopback. It posts
`revision`, `user_id` and `username` to `/api/v1/internal/mattermost/account`
using the pending settings revision. After HTTP 204 the worker reloads the
settings and checks the site, token and account ID. Confirmation replaces the
credential ID and issues a new route revision. The worker submits that new
revision to `/identities` before processing messages.

On the next message after a server or service-account change, the
backend can request proof of the existing DM. A `kind: verify`
claim names the saved channel, recipient, email and optional peer message ID.
The connector reads the existing DM, verifies the two active participants
against the current service account and the peer’s bidirectional email lookup,
and checks any supplied post against its author and channel. It never opens
a DM, sends text, resets a cursor or replays history for verification.

For older records with a null `channel_id`, the worker looks for a unique
existing DM in the service account’s channel list using the verified native
pair. It checks the actual membership and returns the resolved `channel_id`
only on success so the backend can compare the saved digest.

The worker reports `success` only with matching evidence. A confirmed deleted
or missing DM or missing native peer reports `unreachable`. A reused ID with
conflicting evidence, an unavailable history post, ambiguous membership or
an inconclusive HTTP response reports `unknown`. This does not authorize a
binding transfer, fallback or resend.

## Automatic and repeat onboarding

Each saved account can claim automatic and
administrator-requested repeat onboarding jobs from /outbound. The backend authorizes
matched recipients even before their first login.

Grant the dedicated account permission to open DMs and post messages. The
worker validates the recipient ID, rejects the service account as a recipient
and verifies that the DM contains exactly those two accounts. The connector
looks up the job's email independently, opens the DM and rechecks the native
ID against the snapshot before requesting a single-use HTTP 204 grant for
that recipient and channel. Explicit native-ID jobs require the same matched
mapping. If the recipient is missing from the verified snapshot, the worker
fetches the current directory and rebuilds the mapping synchronously once,
including for newly discovered walk-ins. It rejects a changed service account
or an unresolved or conflicting identity before opening the DM.
Invitations require no prior DM, application session or Chat account.
It never posts to a group. Claims are at most once.

If an email invitation refresh changes the route revision, the grant includes
the current `refreshed_revision` for route authorization. The grant and result
both retain the original claim in `revision`.

For email invitations, the worker reports the claimed job ID, configuration
revision and result through `/outbound/{job_id}/result`. Missing or ambiguous
recipients and other failures before requesting a grant count as failure.
A grant alone cannot establish success. The worker requires a created post
with the expected channel, author and text. A definite platform rejection
counts as failure. An uncertain write or lost confirmation remains initiated
without an invitation deadline. The worker never resends the message
automatically. Check the DM before requesting another invitation.

### Native skill buttons

Set `ORG_ID` to the backend organization and `MONGODB_DATABASE` to its Jarvis
database. Supply `MONGODB_URI` via a Secret with `find`, `insert`, `remove` and
`createIndex` on the `actions` collection. The worker creates a TTL index on
`created_at` at startup. Keep the credential lookup URI in `MONGO_URL`.

Set `MATTERMOST_ACTION_URL` to the full URL reachable from the Mattermost
server. Route `POST /api/mattermost/action` to this worker on port 8080.
The local mock uses `MATTERMOST_ACTION_PORT=8081` because its loopback proxy
uses 8080. Use HTTPS outside a trusted private network and allow only the
required callback host in Mattermost. Keep callback bodies out of logs.

All messaging connectors receive the raw cohort onboarding message in `text`
and an ordered `skills` array of `{name, message}` objects, empty when no
skills apply. Mattermost follows the cohort
message with a Markdown bullet list (`- skill name - onboarding message`)
and one native button per skill, labeled with its name. No automatic URL or
suggested connections are added. Without skills, only the cohort message is
sent. With a blank cohort message, the list and buttons stand alone.
Each button sends just its own random token in the integration context.
MongoDB stores its SHA-256 digest and the skill, account, recipient, DM,
onboarding post and UTC creation time. Each click rechecks the account,
recipient binding, original post, DM membership and backend routing before
atomically consuming the matching record. The 24-hour limit applies even
before MongoDB removes expired records. Other buttons remain available.

Jarvis posts the stored skill name in the DM and forwards it to the backend
as the verified user's reply using the new post ID. Polling ignores service
posts. A consumed button cannot retry a platform write, even if the response
is lost. If delivery fails, the user can type the skill name in the DM.

## Personal mining

The backend issues a job with the approved config.base_url (verified site
root), config.channel_ids (nonempty list of 26-character Mattermost channel IDs)
and credentials.token (user's personal access token from the secure backend
credential flow). Never paste tokens into chat. The worker resolves the token
owner through /users/me and checks membership in requested channels.

The worker POSTs to /api/v1/workers/mattermost/claim and uses the returned
job ID and lease for heartbeat, page and finish. Each job scans channel history
newest first, up to 50 posts per page. Checkpoints identify the job, account,
channel scope and pagination position. Retry resumes acknowledged pages within
that job. Fresh jobs rescan to capture edits. The backend must accept empty pages to
advance past empty channels and filtered posts. HTTP 409 from the backend stops the
current lease. Only status codes and exception classes are logged.

Only text and source metadata are mined. No attachments, outbound messages,
agent calls or direct MongoDB access. Explicit deletion markers become deletes.
Ordinary Mattermost history may omit deleted posts. Missing posts or revoked
membership do not by themselves retract old records. Reconcile those in the backend
before relying on the index for ongoing access enforcement.
