# Mattermost connector

Run one replica using the mattermost/ Docker context. The image uses Python
3.13 and the standard library as UID/GID 10001. Authenticate Jarvis requests
with `JARVIS_WORKER_TOKEN` from the Mattermost worker Secret. Restrict egress
to the private Jarvis endpoint and the approved Mattermost site. Redirects
are disabled. The connector needs no inbound port, shared volume or direct
MongoDB access.

Open Jarvis at `/` and LibreChat at `/chat` on the configured gateway.
Public HTTPS terminates at ingress. Kubernetes defaults to HTTP over private
Service DNS for Jarvis calls. Compose uses its private gateway.

The deployment supplies `JARVIS_URL` and the administrator configures the
Mattermost site URL. Each accepts HTTP or HTTPS independently, with no extra
opt-in. The connector verifies certificates and hostnames for HTTPS and never
falls back to HTTP. HTTP carries tokens and message content in plaintext.
Keep HTTP traffic on a trusted, isolated network.

Jarvis provides service settings through /api/v1/internal/mattermost. Set
base_url to MATTERMOST_URL and configure the dedicated account's immutable
user_id and token. The worker checks the instance and /users/me. Keep personal
credentials separate. Receiving, onboarding and personal mining run
independently. Inviting Jarvis never starts a mining job.

## Chat routing

With receiving enabled, Jarvis follows active local channels the service
account belongs to. Direct messages (D) require exactly the service and one
eligible peer. Reopening a DM continues the same conversation. Group messages
(G), private channels (P) and public channels (O) use group routing regardless
of size or creator. The connector does not join channels. Shared or remote
groups and groups with missing or invalid sharing flags are excluded.

Discovery sends /channels the actual site, channel ID, name and full paginated
membership including Jarvis. Membership above 10,000, duplicate rows and
unverifiable snapshots block delivery. A separate refresh loop runs again
60 seconds after each pass. Lost access is reported with an empty membership.
Jarvis must fail closed if refresh takes longer than five minutes.

Jarvis stores each user's group choice on discovery. Opt-out starts active
by default and opt-in starts inactive. Changing this policy leaves existing
choices intact. Users can enable or disable individual or selected chats in
Settings. Jarvis resolves verified identities and maintains separate histories,
prompts and personal model credentials for each eligible user.

The worker applies the backend activation cutoff and checks current membership
again before forwarding text. A changed roster stops the pass until rediscovery.
There is one /inbound request per message, never one per recipient. The group
payload includes the sender, site, channel, full membership, original post ID
and UTC timestamp. Sender eligibility does not determine the audience. Jarvis
fans out to every eligible active member, including an eligible sender.
System, webhook, deleted, service-authored and attachment-only posts are skipped.
Polling cannot observe transient changes between snapshots.

Messages are processed oldest first. /cursor compares the previous checkpoint
and revision. The cursor retains up to 150 acknowledged IDs at the latest
millisecond. Jarvis must deduplicate stable message IDs on retries and timestamp
ties. A conflict triggers a fresh poll.

## Automatic and repeat onboarding

Even when receiving is off, an enabled integration can claim automatic and
administrator-requested repeat onboarding jobs from /outbound. Jarvis authorizes
verified recipients even before their first login. The inbound DM allowlist
(`allowed_senders`) does not restrict outbound onboarding.

Grant the dedicated account permission to open DMs and post messages. The
worker validates the recipient ID, rejects the service account as a recipient
and verifies that the DM contains exactly those two accounts. Jarvis must
bind the channel to the onboarding conversation and return a single-use
HTTP 204 grant before the worker posts the supplied text.
It never posts to a group. Claims are at most once. A failed or ambiguous send
is not retried and may require a new explicit request.

## Personal mining

Jarvis issues a job with an administrator-injected config.base_url (HTTP or HTTPS site
root), config.channel_ids (nonempty list of 26-character Mattermost channel IDs)
and credentials.token (user's personal access token from the secure backend
credential flow). Never paste tokens into chat. The worker resolves the token
owner through /users/me and checks membership in requested channels.

The worker POSTs to /api/v1/workers/mattermost/claim and uses the returned
job ID and lease for heartbeat, page and finish. Each job scans channel history
newest first, up to 50 posts per page. Checkpoints identify the job, account,
channel scope and pagination position. Retry resumes acknowledged pages within
that job. Fresh jobs rescan to capture edits. Jarvis must accept empty pages to
advance past empty channels and filtered posts. HTTP 409 from Jarvis stops the
current lease. Only status codes and exception classes are logged.

Only text and source metadata are mined. No attachments, outbound messages,
agent calls or direct MongoDB access. Explicit deletion markers become deletes.
Ordinary Mattermost history may omit deleted posts. Missing posts or revoked
membership do not by themselves retract old records. Reconcile those in Jarvis
before relying on the index for ongoing access enforcement.
