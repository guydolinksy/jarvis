# Slack routing and history worker

The worker polls Slack for conversations involving the service account, handles explicit one-to-one onboarding requests and runs separate personal mining jobs. It has no inbound listener, persistent volume or local credential store. Build from the repository root with `docker build -f slack/Dockerfile .` to include jarvis-common. Run as UID/GID 10001 with outbound access to the backend and HTTPS access to slack.com.

## Connect a Slack bot without Terminal

### Create and install the app

1. Open [Your Apps](https://api.slack.com/apps) and choose **Create New App** → **From a manifest**. Select the workspace where Jarvis will run.
2. Choose **YAML**, replace the sample with the manifest below, review the permissions and create the app.
3. Open **OAuth & Permissions** and select **Install to Workspace**. Approve the permissions or request approval from a workspace administrator. Reinstall the app if you change its scopes later.
4. Copy the **Bot User OAuth Token** (`xoxb-…`) from **OAuth & Permissions**. Keep it private and paste it only into the matching field in Jarvis.

```yaml
display_information:
  name: Jarvis
  description: Personal AI assistant
  background_color: "#16213E"
features:
  bot_user:
    display_name: Jarvis
    always_online: true
  app_home:
    home_tab_enabled: false
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
oauth_config:
  scopes:
    bot:
      - users:read
      - users:read.email
      - channels:read
      - channels:history
      - groups:read
      - groups:history
      - im:read
      - im:history
      - im:write
      - mpim:read
      - mpim:history
      - chat:write
settings:
  org_deploy_enabled: false
  socket_mode_enabled: false
  token_rotation_enabled: false
```

### Fetch the IDs and save

1. In Jarvis, open **Connectors**, choose **Add connector**, then select **Slack**. In **Add Slack**, paste the token into **Bot User OAuth Token** and choose **Fetch IDs**.
2. Jarvis calls `POST /api/v1/settings/slack/verify` to look up the token's workspace and bot user with Slack `auth.test`. Review the populated **Workspace ID** (`team_id`) and **Service account user ID** (`user_id`). Fetching IDs does not save the connector.
3. Select **Save** to activate sending and receiving. Users can DM Jarvis in the app's **Messages** tab. Invite the app to each channel it should monitor. The worker polls Slack, so no event subscription, public callback or Socket Mode connection is needed.

**Manual fallback.** If **Fetch IDs** is unavailable, open the workspace in Slack's web client. Copy the `T…` segment from `https://app.slack.com/client/T…/…`. Open the Jarvis bot's profile in that workspace and use **More** → **Copy member ID** if available. Enter that `U…` or `W…` value as the service account user ID. Your own member ID, the app ID (`A…`) and the bot ID (`B…`) cannot identify the bot user. If Slack rejects the token, check the installation and recopy the token. Manual IDs cannot fix an invalid token.

**Bot limitations.** Slack can deny bot access to `conversations.replies` in public and private channels. The worker collects replies before advancing the channel cursor, so a denied thread read can stall the entire channel. For full channel thread coverage, use a dedicated user token with reply access. Personal mining separately requires a user token (`xoxp-…`). The bot manifest grants no personal mining access.

## Deployment

The deployment supplies the private backend origin in `JARVIS_URL` and a Slack-scoped backend bearer secret in `JARVIS_WORKER_TOKEN`. Never put a Slack token in these settings. Each process handles one lease at a time. Scale through backend job claims.

Optionally set `JARVIS_CA_FILE` to the path of a read-only PEM bundle mounted by the parent chart and readable by UID 10001. Include one or more trusted self-signed certificates or private CA certificates. Both Slack clients and both backend HTTPS clients retain system trust and hostname verification. Leave the variable unset for system trust alone. An unreadable file or a bundle that fails to load stops startup. Restart the worker after rotating the bundle. MongoDB TLS settings remain separate.

Supply `MONGO_URL` as a secret and allow outbound MongoDB access. Grant only `find` on `jarvis.connector_credentials`. The backend returns a string `credential_id` for the dedicated account. On each active configuration read and identity publication response, the connector looks up that document by `_id` and decrypts it with jarvis-common using the Slack worker bearer. No global encryption key is needed. Missing or invalid credentials defer synchronization. A token change during identity publication also stops that pass so the next pass authenticates again.

Personal mining continues to use leased credentials. The backend owns onboarding, authorization, encrypted MongoDB configuration, scheduling, checkpoints and ingestion. Each claim must contain the following per-user fields.

| Field | Meaning |
| --- | --- |
| config.team_id | Slack workspace ID beginning with T |
| config.user_id | Slack member ID beginning with U or W |
| config.channel_ids | Nonempty array of unique authorized conversation IDs beginning with C, G or D |
| credentials.token | Slack user OAuth access token beginning with xoxp- |

Use the secure credential form. Never submit credentials in a prompt or message. Grant only history scopes for selected conversation types (`channels:history`, `groups:history`, `im:history`, `mpim:history`). The worker calls auth.test before reading and rejects a different workspace, user or bot. No user-controlled Slack host is accepted.

All backend clients use the HTTP or HTTPS scheme configured in `JARVIS_URL`. Supply a host and optional port. A single trailing slash is accepted. Credentials, other paths, queries, fragments and wildcards are rejected. Neither client follows redirects. HTTPS verifies the server certificate. HTTP needs no allowlist or extra switch and carries bearer credentials and message data in plaintext.

In Kubernetes, the default is private HTTP over Service DNS with public HTTPS terminated at ingress. Compose supplies its private gateway origin. The Slack Web API endpoint is fixed at `https://slack.com/api/` and always uses verified TLS.

## Multiple service accounts

One deployment polls `GET /api/v1/internal/slack/configs` every 10 seconds for all saved accounts. Saving an account activates both sending and receiving. The worker picks up changes on its next poll. Add a separate configuration for each workspace and service account, including accounts that share a workspace. The opaque `config_id` selects the configuration. The native `instance` remains the Slack team ID. Duplicate configuration IDs are skipped. Removing an account stops its polling tasks and closes its sessions. Editing an account leaves its worker running. Scheduled polling reads current settings without an extra provider check or test message on save. Deployment controls, authorization and individual chat preferences still apply.

Each configuration has its own backend client, directory snapshot, membership tracking and Slack sessions. Every account-specific internal request carries `X-Jarvis-Config-Id`, including configuration reads, identity publication, discovery, inbound delivery, cursor updates, outbound claims, channel confirmation and result reporting. The backend scopes credentials, authorization, mappings and cursors to that ID. The connector verifies the team and account with Slack and rejects ambiguous recipients. Outbound sends use polling only. Personal mining uses a separate lease client without a service configuration header.

## Workspace identity mapping

Grant the dedicated account `users:read` and `users:read.email` for both reception and proactive onboarding. No additional deployment variables are required. After checking the account and workspace with `auth.test`, the connector reads all pages of `users.list` for that workspace. It accepts active human members with a profile email regardless of Slack email confirmation. Foreign accounts, bots, pending invitations and duplicate active mailboxes cannot establish identity.

The connector trims surrounding whitespace and applies Unicode case folding to Slack and LDAP emails. Publishing a directory match requires one eligible Slack member and one current Jarvis directory entry per address. It publishes the complete set of matched directory UIDs and Slack member IDs to `/api/v1/internal/slack/identities`, scoped to the workspace, dedicated account and configuration revision. It refreshes every 60 seconds and on scope or directory changes. Large workspaces and rate limits can delay refresh. No prior DM or channel membership is needed to discover a match. The worker keeps the directory in memory. Only direct discovery and inbound requests include the verified profile email.

The backend derives each directory UID from the organization and normalized LDAP email. Slack uses that UID as supplied and keeps the workspace and member IDs for account checks. A change to the normalized address creates a new identity. The backend must never transfer an existing Slack binding automatically.

Administrators should control address assignment in Slack, LDAP and the sign-in provider. Self-assigned addresses allow impersonation during matching. Reusing a former employee’s address recreates the same directory UID and may expose the previous user’s data or permissions.

## Invited conversations

Use the dedicated Slack service account for routing. Grant `channels:read`, `groups:read` and `mpim:read` plus the corresponding history scopes for public channels, private channels and multi-person DMs. Use a dedicated user token with access to channel thread replies for complete coverage. A token without reply access can stall a threaded channel. Invitations never authorize personal mining.

The worker lists joined conversations with `users.conversations` and reads every page of `conversations.members`. It verifies that the service account is present and rechecks the roster before submitting each message. It skips cross-workspace channels and rejects incomplete or oversized rosters (over 10,000 members). A separate refresh loop waits 90 seconds between passes and reports missing channels with an empty roster. Rate limits can delay refresh. The backend must reject stale membership after five minutes.

Set `REQUIRE_OPT_IN_CHANNELS` to a JSON array of exact Slack conversation IDs, for example `["C012ABCDEF","G012ABCDEF"]`. Use native `C…` or `G…` IDs for channels and multi-person DMs. Names and one-to-one DM IDs are invalid. The default is `[]`. The worker validates the list at startup and applies it across all configured accounts.

Only group discovery requests to `/api/v1/internal/slack/channels` include `require_opt_in`. Matching IDs send `true` so new members start inactive even under an opt-out policy. Other IDs send `false` and follow the normal policy. Changing the list preserves saved choices.

Discovery sends the workspace, actual channel ID, name and roster to the backend, even for quiet groups. For each verified member, the backend saves the initial state once. Opt-out starts active and opt-in starts inactive. Later policy changes leave existing choices intact. Users manage individual or selected chats in Settings.

Each human message from a current member with a current eligible Slack account produces one inbound request with its author, timestamp, roster and stable channel-plus-timestamp ID. The worker does not select recipients. The backend deduplicates retries and routes to every eligible active member, including the sender when eligible. It keeps each member’s channel history, prompt and model credential separate. Thread replies stay in the same channel context. The worker checks retained roots for new replies and excludes text before the discovery cutoff.

## Interactive replies

Grant the configured account `chat:write` alongside the read scopes above and `im:read` for DMs. Inbound events include the original Slack thread root timestamp in `thread` whenever Slack supplies `thread_ts`, otherwise null. The backend queues only the completed answer or safe generation error (including HTTP 429) from the exact turn submitted for a verified connector message. Answers generated in the LibreChat UI are excluded. All Slack replies go to verified one-to-one DMs.

A separate loop posts the current `revision` to `/api/v1/internal/slack/replies/claim` with the worker bearer and `X-Jarvis-Config-Id`. HTTP 204 ends an empty pass and 409 triggers configuration refresh on the next pass. HTTP 200 consumes one reply. An original DM reply contains `id`, `channel_id`, `channel_type`, `sender`, `message_id`, nullable `thread` and `text`. Original DM replies report their outcome through the same result endpoint as private replies. Neither delivery path retries an uncertain send.

The worker checks the account, workspace, sender eligibility and channel-prefixed message timestamp. It rejects group targets and verifies the original DM peer before posting once in the same DM and thread. Messages without a thread timestamp receive top-level replies. Slack control characters are escaped, formatting, mention expansion and unfurls are disabled, and escaped text over 40,000 characters is truncated with an ellipsis. Inbound polling excludes the service account and bot or app messages to prevent echoes.

### Private group results

For every eligible group member, including the original sender, the backend routes each member’s own result through their primary Jarvis connection. Users can choose it in My Connections. A verified activation DM establishes the primary, and the next verified DM sets it when none exists. If the primary is definitively unreachable, the backend clears it. Whenever no primary exists, the backend routes private results across all eligible onboarding connections.

A private claim contains `kind: "private"`, `id`, `email`, nullable `recipient` and `text`. The worker requires a unique onboarding directory match for the normalized email and checks any supplied Slack peer against it. An optional `channel_id` pins delivery to the existing primary DM. The worker verifies that exact DM, its peer and the two-member roster under the authenticated service account. It never opens or searches for another DM on this path. A null or malformed ID fails closed. Only claims omitting `channel_id` use the onboarding route to open and verify a DM. Both paths send plain text without group metadata, a thread or an onboarding template.

Direct, private and verification jobs report `revision` and `status` to `POST /api/v1/internal/slack/replies/{id}/result` under the same configuration. A confirmed post is `success`. Only a definitive Slack `channel_not_found` for an existing direct, pinned private or verification target reports `unreachable` with `reason: "chat_not_found"`. The backend can then clear the affected primary and route through eligible default DMs. Missing or blocked peers report `unreachable` without a reason and are excluded from delivery. A missing original message or thread reports `unknown`. Direct delivery never opens a replacement chat. An explicit Slack destination rejection or confirmed deleted peer is `unreachable`. A directory miss alone, ambiguous identity, authorization failure, timeout or uncertain post is `unknown` and cannot trigger fallback. The worker may use `users.info` to confirm a missing known peer.

### Continuity after edits

Rotating credentials preserves the worker, backend cursors and primary selection. An edit alone triggers no continuity check. When the next message needs the edited route, the backend can request verification through the same reply queue. A `verify` job carries `id`, `channel_id`, `recipient`, `email` and nullable `message_id`, without text. For a legacy null `channel_id`, the worker lists existing DMs for the peer. It requires exactly one match and returns the verified `channel_id` on success for backend digest comparison. A missing or ambiguous listing returns `unknown`. The authenticated worker checks the unique email binding, existing one-to-one DM and exact two-member roster. When supplied, the original channel-prefixed timestamp must identify a message authored by that peer. Verification never opens a DM, posts a message, submits history or advances a cursor.

The worker reports the result under the current configuration and revision. A verified match returns `success`. Slack reporting the channel missing or confirming an unavailable peer returns `unreachable`. Inconclusive evidence, including an unavailable historical message, returns `unknown` and does not authorize a transfer, fallback or resend.

## Proactive and explicit onboarding

Grant `im:write` and `chat:write` to the dedicated account for onboarding. Each account worker can claim a single authorized request from `/api/v1/internal/slack/outbound`. Automatic and repeat jobs resolve the directory email to a unique Slack member without a previous DM, session or Chat account. Explicit native recipients also require a unique LDAP match. The worker opens the recipient’s direct conversation with `conversations.open`, verifies the peer and channel, and requires backend confirmation of the mapping before sending once. It never posts to groups or automatically retries an uncertain send. A failed or uncertain attempt requires review before another request.

Each outbound claim supplies the raw cohort message in `text` and a required ordered `skills` array of `{name, message}` objects. Slack sends one plain DM with the cohort message followed by one `name - message` line per skill in the supplied order. It adds no bullets, actions, URLs or suggested connections. A blank message is valid with skills, and an empty array is valid with a message. The worker rejects empty invitations before opening a DM.

For email invitations the worker posts the claim revision and outcome to `/api/v1/internal/slack/outbound/{id}/result`. It reports `success` only when Slack acknowledges the message with the expected DM channel and a message timestamp. This confirms submission, not that the recipient read it. A missing or ambiguous recipient, a definite preparation failure, or an explicit rejection produces `failure`. A transport timeout, an uncertain submission, or an unconfirmed report can leave the invitation `initiated` indefinitely. There is no invitation deadline or automatic resend.

## Direct messages to the service account

The service poller and personal mining run independently. Use one replica to avoid redundant Slack reads. Both use the same private backend origin and worker bearer. No inbound port is required.

In the Slack connector settings, set `team_id`, `user_id` and `token` for a dedicated Slack service account with `im:read` and `im:history`. Keep this token separate from personal mining credentials. The worker checks the workspace and account with `auth.test`. The worker accepts only one-to-one DMs with a unique active human peer in the verified workspace snapshot. It sends the normalized profile address as `verified_email` on both discovery and inbound requests, independently of message text. Invited users and new walk-ins can send their first DM before they have a LibreChat binding or appear in the backend sender list. Group authorization is unchanged.

Within a service configuration, each distinct Slack DM channel ID gets its own Chat conversation and cursor, even when the same person owns several channels. A new channel starts with fresh context. Reopening a DM with the same channel ID continues its existing history. Slack threads within that DM share the channel’s conversation.

Each pass reads `/api/v1/internal/slack`, lists direct conversations, and looks up each eligible channel through `/channels` before reading its history. Discovery alone creates no chat. On receipt of the first verified message, the backend checks account bindings, records activity and starts onboarding for a new walk-in. Existing mappings, including explicit onboarding conversations, are preserved. The worker applies the later of the service reception and channel cutoffs, plus the sender cutoff when present. The worker treats `/new` as text. Only peer-authored message text goes to `/inbound`. The channel ID and Slack timestamp identify retries. Each DM and threaded reply carries its original Slack message timestamp in `occurred_at` (UTC with microseconds) so the backend can distinguish historical messages from fresh activity after re-onboarding. After acceptance or duplicate acknowledgment, `/cursor` advances conditionally.

Grant `chat:write` to send the configured error when no onboarding cohort matches. If the first accepted direct `/inbound` response contains a nonblank `walk_in_error` of up to 4,000 characters, the receiving account posts that text unchanged to the same verified DM before advancing the cursor. Group and duplicate responses cannot trigger a reply. An unconfirmed send is logged without message content and is never retried.

The worker waits 30 seconds between passes. It scans retained DM history to find fresh replies to older roots, which can be slow under Slack rate limits. It excludes pre-eligibility text from delivery. The routing poller does not download files or forward edit and deletion events.

## Mining behavior

The worker posts to `/api/v1/workers/slack/claim` and uses the returned job ID and lease for heartbeat, page and finish operations. Heartbeats run every 60 seconds during reads and rate-limit waits. HTTP 409 stops processing. A lost renewal leaves recovery to lease expiry.

Each new job scans the selected histories and threaded replies, including older threads with new replies. Pages carry stable workspace/channel/timestamp record IDs and Slack provenance. The backend assigns private access and versions. Checkpoints advance only after page acknowledgment. An expired Slack cursor replays the affected history or thread. A page may carry only a checkpoint when there is no text. Full scans can be slow on rate-limited workspaces.

Only message text is ingested. File bodies and reactions are excluded. Explicit tombstones generate deletes. Missing history alone cannot distinguish a deletion from retention or lost access, so removals and permission revocation require backend reconciliation. Revoke the retired Slack app credentials if the former bot was installed.
