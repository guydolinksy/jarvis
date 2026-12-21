# Slack routing and history worker

The worker polls Slack for conversations involving the service account, handles explicit one-to-one onboarding requests and runs separate personal mining jobs. It has no inbound listener, database connection, persistent volume or local credential store. Build with this directory as context. Run as UID/GID 10001 with outbound access to the backend and HTTPS access to slack.com.

## Deployment

The deployment supplies the private backend origin in `JARVIS_URL` and a Slack-scoped backend bearer secret in `JARVIS_WORKER_TOKEN`. Never put a Slack token in these settings. Each process handles one lease at a time. Scale through backend job claims.

The backend owns onboarding, authorization, encrypted MongoDB configuration, scheduling, checkpoints and ingestion. Each claim must contain the following per-user fields.

| Field | Meaning |
| --- | --- |
| config.team_id | Slack workspace ID beginning with T |
| config.user_id | Slack member ID beginning with U or W |
| config.channel_ids | Nonempty array of unique authorized conversation IDs beginning with C, G or D |
| credentials.token | Slack user OAuth access token beginning with xoxp- |

Use the secure credential form. Never submit credentials in a prompt or message. Grant only history scopes for selected conversation types (`channels:history`, `groups:history`, `im:history`, `mpim:history`). The worker calls auth.test before reading and rejects a different workspace, user or bot. No user-controlled Slack host is accepted.

Both backend clients use the HTTP or HTTPS scheme configured in `JARVIS_URL`. Supply a host and optional port. A single trailing slash is accepted. Credentials, other paths, queries, fragments and wildcards are rejected. Neither client follows redirects. HTTPS verifies the server certificate. HTTP needs no allowlist or extra switch and carries bearer credentials and message data in plaintext.

In Kubernetes, the default is private HTTP over Service DNS with public HTTPS terminated at ingress. Compose supplies its private gateway origin. The Slack Web API endpoint is fixed at `https://slack.com/api/` and always uses verified TLS.

## Workspace identity mapping

Grant the dedicated account `users:read` and `users:read.email` for both reception and proactive onboarding. No additional deployment variables are required. After checking the account and workspace with `auth.test`, the connector reads all pages of `users.list` for that workspace. It accepts active human members with an explicitly confirmed email (`is_email_confirmed: true`). Missing confirmation, foreign accounts, bots, pending invitations and duplicate active mailboxes cannot establish identity. If Slack omits the confirmation field, the affected accounts cannot route or receive invitations.

The connector matches ASCII email addresses case-insensitively against the backend’s verified directory. It publishes the complete set of matched directory UIDs and Slack member IDs to `/api/v1/internal/slack/identities`, scoped to the workspace, dedicated account and configuration revision. It refreshes every 60 seconds and on scope or directory changes. Large workspaces and rate limits can delay refresh. No prior DM or channel membership is needed to discover a match. The worker keeps the directory in memory and never forwards Slack profile data in message payloads.

## Invited conversations

Use the dedicated Slack service account for routing. Grant `channels:read`, `groups:read` and `mpim:read` plus the corresponding history scopes for public channels, private channels and multi-person DMs. Use a dedicated user token with access to channel thread replies for complete coverage. A token without reply access can stall a threaded channel. Invitations never authorize personal mining.

The worker lists joined conversations with `users.conversations` and reads every page of `conversations.members`. It verifies that the service account is present and rechecks the roster before submitting each message. It skips cross-workspace channels and rejects incomplete or oversized rosters (over 10,000 members). A separate refresh loop waits 90 seconds between passes and reports missing channels with an empty roster. Rate limits can delay refresh. The backend must reject stale membership after five minutes.

Discovery sends the workspace, actual channel ID, name and roster to the backend, even for quiet groups. For each verified member, the backend saves the initial state once. Opt-out starts active and opt-in starts inactive. Later policy changes leave existing choices intact. Users manage individual or selected chats in Settings.

Each human message from a current member with a verified Slack identity produces one inbound request with its author, timestamp, roster and stable channel-plus-timestamp ID. The worker does not select recipients. The backend deduplicates retries and routes to every eligible active member, including the sender when eligible. It keeps each member’s channel history, prompt and model credential separate. Thread replies stay in the same channel context. The worker checks retained roots for new replies and excludes text before the discovery cutoff.

## Proactive and explicit onboarding

Grant `im:write` and `chat:write` to the dedicated account for onboarding. Even with reception disabled, the worker can claim a single authorized request from `/api/v1/internal/slack/outbound`. Automatic and repeat jobs resolve the directory email to a unique Slack member without a previous DM, session or Chat account. Explicit native recipients must also be verified Slack members. The worker opens the recipient’s direct conversation with `conversations.open`, verifies the peer and channel, and requires backend confirmation of the mapping before sending once. It never posts to groups or automatically retries an uncertain send. A failed or uncertain attempt requires review before another request.

## Direct messages to the service account

The service poller and personal mining run independently. Use one replica to avoid redundant Slack reads. Both use the same private backend origin and worker bearer. No inbound port is required.

In the Slack connector settings, enable reception and set `team_id`, `user_id` and `token` for a dedicated Slack service account with `im:read` and `im:history`. Keep this token separate from personal mining credentials. The worker checks the workspace and account with `auth.test`. The worker checks each peer against its verified workspace snapshot and the backend’s authorized senders. Select a monitored group if group membership is ambiguous.

Within a workspace, each distinct Slack DM channel ID gets its own Chat conversation and cursor, even when the same person owns several channels. A new channel starts with fresh context. Reopening a DM with the same channel ID continues its existing history. Slack threads within that DM share the channel’s conversation.

Each pass reads `/api/v1/internal/slack`, lists direct conversations, and looks up each eligible channel through `/channels` before reading its history. Discovery alone creates no chat. On the first authorized message, the backend creates and saves a new owner-bound Chat conversation for an unmapped channel. Existing mappings, including explicit onboarding conversations, are preserved. The backend owns atomic creation and deduplication across replicas and restarts. Eligibility starts when the service and sender are authorized, so discovery can include the first DM. The worker treats `/new` as text. Only peer-authored message text goes to `/inbound`. The channel ID and Slack timestamp identify retries. After acceptance or duplicate acknowledgment, `/cursor` advances conditionally.

The worker waits 30 seconds between passes. It scans retained DM history to find fresh replies to older roots, which can be slow under Slack rate limits. It excludes pre-eligibility text from delivery. The routing poller does not download files or forward edit and deletion events.

## Mining behavior

The worker posts to `/api/v1/workers/slack/claim` and uses the returned job ID and lease for heartbeat, page and finish operations. Heartbeats run every 60 seconds during reads and rate-limit waits. HTTP 409 stops processing. A lost renewal leaves recovery to lease expiry.

Each new job scans the selected histories and threaded replies, including older threads with new replies. Pages carry stable workspace/channel/timestamp record IDs and Slack provenance. The backend assigns private access and versions. Checkpoints advance only after page acknowledgment. An expired Slack cursor replays the affected history or thread. A page may carry only a checkpoint when there is no text. Full scans can be slow on rate-limited workspaces.

Only message text is ingested. File bodies and reactions are excluded. Explicit tombstones generate deletes. Missing history alone cannot distinguish a deletion from retention or lost access, so removals and permission revocation require backend reconciliation. Revoke the retired Slack app credentials if the former bot was installed.
