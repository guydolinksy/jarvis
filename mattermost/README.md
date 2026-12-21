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
Service DNS in Kubernetes and through the private gateway in Compose.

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
No preset Mattermost endpoint or setup script is required. The server verifies
the account before saving. The connector reads the verified settings from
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
duplicate responses cannot trigger replies. An uncertain send is not retried.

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
mapping. Invitations require no prior DM, application session or Chat account.
It never posts to a group. Claims are at most once.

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
