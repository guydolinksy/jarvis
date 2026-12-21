# Mattermost connector

Run one replica using the mattermost/ Docker context. The image uses Python
3.13 and the standard library as UID/GID 10001. Authenticate backend requests
with `JARVIS_WORKER_TOKEN` from the Mattermost worker Secret. Restrict egress
to the private backend endpoint and the approved Mattermost site. Redirects
are disabled. The connector needs no inbound port, shared volume or direct
MongoDB access.

Open the management app at `/` and Chat at `/chat` on the configured gateway.
Public HTTPS terminates at ingress. Kubernetes defaults to HTTP over private
Service DNS for backend calls. Compose uses its private gateway.

The deployment supplies `JARVIS_URL` and the administrator configures the
Mattermost site URL. Each accepts HTTP or HTTPS independently, with no extra
opt-in. The connector verifies certificates and hostnames for HTTPS and never
falls back to HTTP. HTTP carries tokens and message content in plaintext.
Keep HTTP traffic on a trusted, isolated network.

The backend provides service settings through /api/v1/internal/mattermost. Set
base_url to MATTERMOST_URL and configure the dedicated account's immutable
user_id and token. The worker checks the instance and /users/me. Keep personal
credentials separate. Choose a site-specific display name for the service
account. Mattermost shows that name alongside messages. Receiving, onboarding and personal mining run
independently. Inviting the service account never starts a mining job.

## Identity mapping

The connector reads the backend's current directory of LDAP UIDs and verified
email addresses. Grant the dedicated account access to Mattermost API v4
`GET /users/email/{email}` and `GET /users/{id}`, including email visibility
and verification status. No platform ID attribute or previous chat is required.
For local Compose the internal site is `http://mock-mattermost:8065/mock/mattermost`.

The connector refreshes a complete mapping on a 60-second interval and when
the directory or service revision changes. It requires both lookups to agree
on a local active human account with `email_verified=true`. Duplicate UIDs,
addresses or member IDs, hidden email, bots and the service account cannot
establish a mapping. The worker posts only UID and native ID pairs to
`/identities`, scoped by instance, service account and revision. An interrupted
lookup pass due to a transport error does not publish a partial snapshot.

## Chat routing

With receiving enabled, the connector follows active local channels the service
account belongs to. Direct messages (D) require exactly the service and one
eligible peer. Reopening a DM continues the same conversation. Group messages
(G), private channels (P) and public channels (O) use group routing regardless
of size or creator. The connector does not join channels. Shared or remote
groups and groups with missing or invalid sharing flags are excluded.

Discovery sends /channels the actual site, channel ID, name and full paginated
membership including the service account. Membership above 10,000, duplicate rows and
unverifiable snapshots block delivery. A separate refresh loop runs again
60 seconds after each pass. Lost access is reported with an empty membership.
The backend must fail closed if refresh takes longer than five minutes.

The backend stores each user's group choice on discovery. Opt-out starts active
by default and opt-in starts inactive. Changing this policy leaves existing
choices intact. Users can enable or disable individual or selected chats in
Settings. The connector rechecks the sender against the mapping before
forwarding a post. Unmapped senders are skipped. The full native roster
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

Even when receiving is off, an enabled integration can claim automatic and
administrator-requested repeat onboarding jobs from /outbound. The backend authorizes
verified recipients even before their first login. The inbound DM allowlist
(`allowed_senders`) does not restrict outbound onboarding.

Grant the dedicated account permission to open DMs and post messages. The
worker validates the recipient ID, rejects the service account as a recipient
and verifies that the DM contains exactly those two accounts. The connector
looks up the job's email independently, opens the DM and rechecks the native
ID against the snapshot before requesting a single-use HTTP 204 grant for
that recipient and channel. Explicit native-ID jobs require the same verified
mapping. Invitations require no prior DM, application session or Chat account.
It never posts to a group. Claims are at most once. A failed or ambiguous send
is not retried and may require a new explicit request.

## Personal mining

The backend issues a job with an administrator-injected config.base_url (HTTP or HTTPS site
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
