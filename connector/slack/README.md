# Slack routing and history worker

The worker polls Slack for conversations involving the service account, handles explicit one-to-one onboarding requests and runs separate personal mining jobs. A private listener handles personal sends. The worker needs no persistent volume or local credential store. Build from the repository root with `docker build -f connector/slack/Dockerfile .` to include jarvis-common. Run as UID/GID 10001 with outbound access to the backend and HTTPS access to slack.com.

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
  socket_mode_enabled: true
  interactivity:
    is_enabled: true
  token_rotation_enabled: false
```

### Fetch the IDs and save

1. In Jarvis, open **Connectors**, choose **Add connector**, then select **Slack**. In **Add Slack**, paste the token into **Bot User OAuth Token** and choose **Fetch IDs**.
2. Jarvis calls `POST /api/v1/settings/slack/verify` to look up the token's workspace and bot user with Slack `auth.test`. Review the populated **Workspace ID** (`team_id`) and **Service account user ID** (`user_id`). Fetching IDs does not save the connector.
3. Open **Basic Information → App-Level Tokens** in the same Slack app. Generate an app-level token with `connections:write`. Paste the `xapp-…` token into **App-Level Token** in Jarvis. Existing Slack apps need both **Socket Mode** and **Interactivity & Shortcuts** enabled. No public request URL or event subscription is needed.
4. Select **Save** to activate sending and receiving. Users can DM Jarvis in the app's **Messages** tab. Invite the app to each channel it should monitor.

Every service configuration requires both tokens from the same Slack app. On edit, leave either token field blank to keep its saved value or paste a replacement to rotate it. Neither token can be cleared. A personal or service user token cannot receive bot interactions. See [Slack Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/).

**Manual fallback.** If **Fetch IDs** is unavailable, open the workspace in Slack's web client. Copy the `T…` segment from `https://app.slack.com/client/T…/…`. Open the Jarvis bot's profile in that workspace and use **More** → **Copy member ID** if available. Enter that `U…` or `W…` value as the service account user ID. Your own member ID, the app ID (`A…`) and the bot ID (`B…`) cannot identify the bot user. If Slack rejects the token, check the installation and recopy the token. Manual IDs cannot fix an invalid token.

**Bot limitations.** Slack can deny bot access to `conversations.replies` in public and private channels. The worker collects replies before advancing the channel cursor, so a denied thread read can stall the entire channel. Personal mining separately requires a user token (`xoxp-…`). The bot manifest grants no personal mining access.

## Trusted workflows

The deployed `connector.py` starts the personal listener, supervises independent account loops, manages collection leases and injects scoped Slack sessions. The Docker image and Compose source mount use the same entrypoint and modules. The host directly imports each bundled workflow's Python code under `scripts/`. The adjacent policies describe the decisions enforced by those scripts. Incoming messages cannot choose executable paths.

- [Directory matching](skills/directory/SKILL.md) and [inbound routing](skills/inbound/SKILL.md) share per-configuration identity evidence.
- [Welcome delivery](skills/onboarding/SKILL.md) and [Socket Mode actions](skills/actions/SKILL.md) share a lock to serialize binding and selection.
- [Private replies](skills/replies/SKILL.md) include read-only continuity verification.
- [Personal sends](skills/personal/SKILL.md) and [personal collection](skills/collection/SKILL.md) use independent owner grants.

`access.py` holds shared account, recipient and membership checks. The local `adapter/` handles Slack HTTPS, pagination, payload formatting and Socket Mode transport. Only the trusted host and its workflow scripts communicate with BE. Shared Jarvis session code resolves credentials.

## Deployment

Set `JARVIS_URL` to the private backend origin (Compose uses `http://be:8000`). The worker calls only `/api/v1/internal/*` and `/api/v1/workers/*` on this listener. These calls have no caller authentication. Restrict access to the private network. Each process handles one lease at a time. Scale through backend job claims.

Optionally set `JARVIS_CA_FILE` to the path of a read-only PEM bundle mounted by the parent chart and readable by UID 10001. Include one or more trusted self-signed certificates or private CA certificates. Slack HTTPS clients retain system trust and hostname verification. The worker loads the bundle at startup even with a private HTTP backend. Leave the variable unset for system trust alone. An unreadable file or a bundle that fails to load stops startup. Restart the worker after rotating the bundle. MongoDB TLS settings remain separate.

Supply `MONGO_URL` as a secret and grant the shared session resolver only `find` on `jarvis.connector_credentials`. Supply only the Slack entry from BE’s `CONNECTOR_CREDENTIAL_KEYS` as `CREDENTIAL_KEY`, a random value of at least 32 ASCII characters. Keep encryption keys local to the trusted runtime.

Each active configuration read and identity publication returns fresh `credential_id` and `app_credential_id` references. The host immediately resolves both through `jarvis_common.sessions.service_credential_async`. Service grants expire after 60 seconds and carry no personal UID. A missing, invalid or expired grant stops that pass. A changed token during directory publication also stops the pass. The host compares the resolved pair because the references themselves can rotate on every read.

Only the bot token authenticates the service Web API client. Socket Mode uses the app token and requires outbound HTTPS to `slack.com/api/apps.connections.open` and WSS to the Slack-provided host under `*.slack.com` on port 443. The WebSocket uses the same trusted certificates as the HTTP client. The host refreshes socket configuration every 15 seconds and checks the queued app token fingerprint against a fresh grant before acting.

Personal mining claims carry a credential reference alongside the job ID, owner, lease, checkpoint and configuration. The worker retrieves the encrypted MongoDB record with `claim_credentials`, checks its 60-second expiry and exact job ID, and uses the decrypted `credentials.token` (`xoxp-…`) only for that job. The backend owns onboarding, authorization, scheduling, checkpoints and ingestion.

| Field | Meaning |
| --- | --- |
| config.config_id | Required ID of the selected Slack service configuration |
| config.team_id | Slack workspace ID beginning with T |
| config.user_id | Slack member ID beginning with U or W |
| config.channel_ids | Nonempty array of unique authorized conversation IDs beginning with C, G or D |
| credential_id | Temporary reference to the encrypted mining credential in jarvis.connector_credentials |

Use the secure credential form. Never submit credentials in a prompt or message. Grant only history scopes for selected conversation types (`channels:history`, `groups:history`, `im:history`, `mpim:history`). The worker calls auth.test before reading and rejects a different workspace, user or bot. No user-controlled Slack host is accepted.

Use a private HTTP origin in `JARVIS_URL` for the shared personal credential resolver and worker calls. Supply a host and optional port. A single trailing slash is accepted. Credentials, other paths, queries, fragments and wildcards are rejected. Backend clients do not follow redirects. HTTP carries lease identifiers and message data in plaintext. Slack tokens stay out of backend responses.

In Kubernetes, the default is private HTTP over Service DNS with public HTTPS terminated at ingress. Compose supplies the private backend origin. The Slack Web API endpoint is fixed at `https://slack.com/api/` and always uses verified TLS.

## Explicit Slack sends

Keep `POST /send` on private TCP port 8091 off ingress and restrict access to the trusted backend. The endpoint has no service authentication. Keep bodies and credentials out of logs.

Supply exactly six strings, `user_id` (Jarvis owner), `config_id` (exact Slack service configuration), `channel` (native conversation ID), `text` (up to 4,000 characters), `at` (ISO 8601 with UTC offset, up to microseconds) and `as` (`me` or `assistant`). BE checks the owner, destination and Restrictions before dispatch. The caller cannot provide credentials.

- For `me`, the shared listener submits the identifiers, sender choice and cutoff to `POST /api/v1/workers/slack/personal`. The resolver uses the returned credential reference to load the encrypted grant from MongoDB. It checks expiry, binding and send permission. The worker requires the selected configuration, personal workspace, member and granted channel.
- For `assistant`, the worker reads the current service configuration through the scoped internal Slack client and resolves its credentials locally. Require an allowed DM peer or known group after BE authorization. No sender fallback is available.

Both identities need `chat:write` and the applicable metadata and history scopes for channels, groups, IMs and MPIMs. The worker checks `auth.test`, the exact active conversation and membership. It rejects external and organization-wide shares. Before posting escaped plain text once, it scans retained history and threaded replies from all authors, including the sender, then checks the channel head again. Slack reads and writes are separate operations. A concurrent message can arrive after a read.

HTTP 200 returns `message_id` as `channel:ts`. Any newer message blocks delivery with 409 `stale`. Incomplete pagination, denied thread access, limited history, insufficient precision, overlapping explicit sends or a history scan exceeding 20 seconds block delivery with 424 `freshness_unavailable`. Large conversations and bot restrictions on thread reads can therefore prevent sending. Other errors include 403 `forbidden`, 422 `invalid`, 503 `unavailable` and 502 `uncertain`. Do not retry an uncertain write.

## Multiple service accounts

One deployment polls `GET /api/v1/internal/slack/configs` every 10 seconds for all saved accounts. Saving an account activates both sending and receiving. The worker picks up changes on its next poll. Add a separate configuration for each workspace and service account, including accounts that share a workspace. The opaque `config_id` selects the configuration. The native `instance` remains the Slack team ID. A workspace ID alone cannot select an account, even in a workspace with one configured service. Duplicate configuration IDs are skipped. Removing an account stops its polling tasks and closes its sessions. Editing an account leaves its worker running. Scheduled polling reads current settings without an extra provider check or test message on save. Deployment controls, authorization and individual chat preferences still apply.

Each configuration has its own backend client, directory snapshot, membership tracking and Slack sessions. Every account-specific internal request carries `X-Jarvis-Config-Id`, including configuration reads, identity publication, discovery, inbound delivery, cursor updates, outbound claims, channel confirmation and result reporting. The backend scopes credentials, authorization, mappings and cursors to that ID. The connector verifies the team and account with Slack and rejects ambiguous recipients. Service-account sends use polling only. Personal mining uses a separate lease client without a service configuration header.

## Workspace identity mapping

Grant the dedicated account `users:read` and `users:read.email` for both reception and proactive onboarding. No additional deployment variables are required. After checking the account and workspace with `auth.test`, the connector reads all pages of `users.list` for that workspace. It accepts active human members with a profile email regardless of Slack email confirmation. Foreign accounts, bots, pending invitations and duplicate active mailboxes cannot establish identity.

The connector trims surrounding whitespace and applies Unicode case folding to Slack and LDAP emails. Publishing a directory match requires one eligible Slack member and one current Jarvis directory entry per address. It publishes the complete set of matched directory UIDs and Slack member IDs to `/api/v1/internal/slack/identities`, scoped to the workspace, dedicated account and configuration revision. It refreshes every 60 seconds and on scope or directory changes. Large workspaces and rate limits can delay refresh. No prior DM or channel membership is needed to discover a match. The worker keeps the directory in memory. Only direct discovery and inbound requests include the verified profile email.

The backend derives each directory UID from the organization and normalized LDAP email. Slack uses that UID as supplied and keeps the workspace and member IDs for account checks. A change to the normalized address creates a new identity. The backend must never transfer an existing Slack binding automatically.

Administrators should control address assignment in Slack, LDAP and the sign-in provider. Self-assigned addresses allow impersonation during matching. Reusing a former employee’s address recreates the same directory UID and may expose the previous user’s data or permissions.

## Invited conversations

Use the dedicated Slack service account for routing. Grant `channels:read`, `groups:read` and `mpim:read` plus the corresponding history scopes for public channels, private channels and multi-person DMs. A token without reply access can stall a threaded channel. Invitations never authorize personal mining.

The worker lists joined conversations with `users.conversations` and reads every page of `conversations.members`. It verifies that the service account is present and rechecks the roster before submitting each message. It skips cross-workspace channels and rejects incomplete or oversized rosters (over 10,000 members). A separate refresh loop waits 90 seconds between passes and reports missing channels with an empty roster. Rate limits can delay refresh. The backend must reject stale membership after five minutes.

Set `REQUIRE_OPT_IN_CHANNELS` to a JSON array of exact Slack conversation IDs, for example `["C012ABCDEF","G012ABCDEF"]`. Use native `C…` or `G…` IDs for channels and multi-person DMs. Names and one-to-one DM IDs are invalid. The default is `[]`. The worker validates the list at startup and applies it across all configured accounts.

Only group discovery requests to `/api/v1/internal/slack/channels` include `require_opt_in`. Matching IDs send `true` so new members start inactive even under an opt-out policy. Other IDs send `false` and follow the normal policy. Changing the list preserves saved choices.

Discovery sends the workspace, actual channel ID, name and roster to the backend, even for quiet groups. For each verified member, the backend saves the initial state once. Opt-out starts active and opt-in starts inactive. Later policy changes leave existing choices intact. Users manage individual or selected chats in Settings.

Each human message from a current member with a current eligible Slack account produces one inbound request with its author, timestamp, roster and stable channel-plus-timestamp ID. The worker does not select recipients. The backend deduplicates retries and routes to every eligible active member, including the sender when eligible. It keeps each member’s channel history, prompt and model credential separate. Thread replies stay in the same channel context. The worker checks retained roots for new replies and excludes text before the discovery cutoff.

## Interactive replies

Grant the configured account `chat:write` alongside the read scopes above and `im:read` for DMs. Inbound events include the original Slack thread root timestamp in `thread` whenever Slack supplies `thread_ts`, otherwise null. The backend queues only the completed answer or safe generation error (including HTTP 429) from the exact turn submitted for a verified connector message. Answers generated in the LibreChat UI are excluded. All Slack replies go to verified one-to-one DMs.

A separate loop posts the current `revision` to `/api/v1/internal/slack/replies/claim` with `X-Jarvis-Config-Id`. HTTP 204 ends an empty pass and 409 triggers configuration refresh on the next pass. HTTP 200 consumes one reply. An original DM reply contains `id`, `channel_id`, `channel_type`, `sender`, `message_id`, nullable `thread` and `text`. Original DM replies report their outcome through the same result endpoint as private replies. Neither delivery path retries an uncertain send.

The worker checks the account, workspace, sender eligibility and channel-prefixed message timestamp. It rejects group targets and verifies the original DM peer before posting once in the same DM and thread. Messages without a thread timestamp receive top-level replies. Slack control characters are escaped, formatting, mention expansion and unfurls are disabled, and escaped text over 40,000 characters is truncated with an ellipsis. Inbound polling excludes the service account and bot or app messages to prevent echoes.

### Private group results

For every eligible group member, including the original sender, the backend routes each member’s own result through their primary Jarvis connection. Users can choose it in My Connections. A verified activation DM establishes the primary, and the next verified DM sets it when none exists. If the primary is definitively unreachable, the backend clears it. Whenever no primary exists, the backend routes private results across all eligible onboarding connections.

A private claim contains `kind: "private"`, `id`, `email`, nullable `recipient` and `text`. The worker requires a unique onboarding directory match for the normalized email and checks any supplied Slack peer against it. An optional `channel_id` pins delivery to the existing primary DM. The worker verifies that exact DM, its peer and the two-member roster under the authenticated service account. It never opens or searches for another DM on this path. A null or malformed ID fails closed. Only claims omitting `channel_id` use the onboarding route to open and verify a DM. Both paths send plain text without group metadata, a thread or an onboarding template.

Direct, private and verification jobs report `revision` and `status` to `POST /api/v1/internal/slack/replies/{id}/result` under the same configuration. A confirmed post is `success`. Only a definitive Slack `channel_not_found` for an existing direct, pinned private or verification target reports `unreachable` with `reason: "chat_not_found"`. The backend can then clear the affected primary and route through eligible default DMs. Missing or blocked peers report `unreachable` without a reason and are excluded from delivery. A missing original message or thread reports `unknown`. Direct delivery never opens a replacement chat. An explicit Slack destination rejection or confirmed deleted peer is `unreachable`. A directory miss alone, ambiguous identity, authorization failure, timeout or uncertain post is `unknown` and cannot trigger fallback. The worker may use `users.info` to confirm a missing known peer.

### Continuity after edits

Rotating credentials preserves the worker, backend cursors and primary selection. An edit alone triggers no continuity check. When the next message needs the edited route, the backend can request verification through the same reply queue. A `verify` job carries `id`, `channel_id`, `recipient`, `email` and nullable `message_id`, without text. For a legacy null `channel_id`, the worker lists existing DMs for the peer. It requires exactly one match and returns the verified `channel_id` on success for backend digest comparison. A missing or ambiguous listing returns `unknown`. The worker checks the unique email binding, existing one-to-one DM and exact two-member roster. When supplied, the original channel-prefixed timestamp must identify a message authored by that peer. Verification never opens a DM, posts a message, submits history or advances a cursor.

The worker reports the result under the current configuration and revision. A verified match returns `success`. Slack reporting the channel missing or confirming an unavailable peer returns `unreachable`. Inconclusive evidence, including an unavailable historical message, returns `unknown` and does not authorize a transfer, fallback or resend.

## Proactive and explicit onboarding

Grant `im:write` and `chat:write` to the dedicated account for onboarding. Each account worker can claim a single authorized request from `/api/v1/internal/slack/outbound`. Automatic and repeat jobs resolve the directory email to a unique Slack member without a previous DM, session or Chat account. Explicit native recipients also require a unique LDAP match. The worker opens the recipient’s direct conversation with `conversations.open`, verifies the peer and channel, and requires backend confirmation of the mapping before sending once. It never posts to groups or automatically retries an uncertain send. A failed or uncertain attempt requires review before another request.

Each outbound claim supplies the raw cohort message in `text` and a required ordered `skills` array of `{name, message}` objects. Slack sends one DM with the cohort message followed by one `name - message` line per skill in the supplied order. A blank message is valid with skills, and an empty array is valid with a message. The worker rejects empty invitations before opening a DM.

In a skill message, use Markdown links such as `[Alfred for Windows](https://jarvis.example/static/alfred/Alfred-Setup.exe)` or `[Connect](http://localhost:8080/?platform=mattermost#connections)`. Slack displays the label as a native link. The plain-text fallback includes the label and URL. Only absolute HTTP and HTTPS links without embedded credentials are supported. The cohort message, skill names, other prose and Slack mention syntax stay literal. The worker disables link previews and adds no suggested connections.

### Choosing a skill in Slack

The welcome includes a [Block Kit button](https://docs.slack.dev/reference/block-kit/block-elements/button-element/) for each offered skill in order. Selecting one submits `Onboard skill <name>` once as your private reply using the stored skill name. Only that button disappears. After the last selection the welcome text and authored links remain. Actions expire after 24 hours. An expired button may remain visible but cannot submit a reply. The welcome preserves full skill names when a button label needs shortening to 75 characters.

The worker groups buttons in [rows of up to 25](https://docs.slack.dev/reference/block-kit/blocks/actions-block/) with one rich-text block, up to 1,225 buttons per welcome. The backend supplies a distinct opaque value per skill in `callback_data`. After Slack acknowledges the DM, the worker binds the values to the exact DM and message timestamp at `/api/v1/internal/slack/buttons/bind`. An uncertain send is never repeated.

The worker shares one connection per app token. Slack can deliver an interaction through any open socket for the app. The action ID selects a candidate configuration, and the socket's app ID, current credentials, workspace, bot, verified human directory match, DM roster and original post are checked before a selection can take effect. Socket acknowledgement only confirms receipt. The backend validates the binding and expiry and consumes the action atomically with the private reply at `/buttons/click`. The worker uses `chat.update` and the remaining buttons from the backend, checking `/buttons/state` for concurrent changes. Only an explicit HTTP 429 permits one delayed edit retry after refreshing state. An uncertain edit can leave a stale button visible, but cannot resubmit the skill. Keep other consumers of this Slack app disconnected to avoid losing interactions to them.

For email invitations the worker posts the claim revision and outcome to `/api/v1/internal/slack/outbound/{id}/result`. It reports `success` only when Slack acknowledges the message with the expected DM channel and a message timestamp. This confirms submission, not that the recipient read it. A missing or ambiguous recipient, a definite preparation failure, or an explicit rejection produces `failure`. A transport timeout, an uncertain submission, or an unconfirmed report can leave the invitation `initiated` indefinitely. There is no invitation deadline or automatic resend.

## Direct messages to the service account

The service poller and personal mining run independently. Use one replica to avoid redundant Slack reads. Both use the same private backend origin. Only personal sending requires inbound access.

In the Slack connector settings, set `team_id`, `user_id`, the bot `token` with `im:read` and `im:history`, and the Socket Mode `app_token` with `connections:write`. Keep both tokens separate from personal mining credentials. The worker checks the workspace and account with `auth.test`. The worker accepts only one-to-one DMs with a unique active human peer in the verified workspace snapshot. It sends the normalized profile address as `verified_email` on both discovery and inbound requests, independently of message text. Invited users and new walk-ins can send their first DM before they have a LibreChat binding or appear in the backend sender list. Group authorization is unchanged.

Within a service configuration, each distinct Slack DM channel ID gets its own Chat conversation and cursor, even when the same person owns several channels. A new channel starts with fresh context. Reopening a DM with the same channel ID continues its existing history. Slack threads within that DM share the channel’s conversation.

Each pass reads `/api/v1/internal/slack`, lists direct conversations, and looks up each eligible channel through `/channels` before reading its history. Discovery alone creates no chat. On receipt of the first verified message, the backend checks account bindings, records activity and starts onboarding for a new walk-in. Existing mappings, including explicit onboarding conversations, are preserved. The worker applies the later of the service reception and channel cutoffs, plus the sender cutoff when present. The worker treats `/new` as text. Only peer-authored message text goes to `/inbound`. The channel ID and Slack timestamp identify retries. Each DM and threaded reply carries its original Slack message timestamp in `occurred_at` (UTC with microseconds) so the backend can distinguish historical messages from fresh activity after re-onboarding. After acceptance or duplicate acknowledgment, `/cursor` advances conditionally.

Grant `chat:write` to send the configured error when no onboarding cohort matches. If the first accepted direct `/inbound` response contains a nonblank `walk_in_error` of up to 4,000 characters, the receiving account posts that text unchanged to the same verified DM before advancing the cursor. Group and duplicate responses cannot trigger a reply. An unconfirmed send is logged without message content and is never retried.

Creating or replacing a Slack configuration requires both `poll_interval_seconds` (integer from 1 to 120) and `sync_interval_seconds` (integer from 1 to 86400). A partial update can retain valid stored intervals. Neither interval has a fallback. The DM and group history loops each wait `poll_interval_seconds` after a successful pass. Each pass reads the top-level value from the current configuration, including any updated configuration returned by identity publication. A missing or invalid polling interval stops the pass and logs the field name. The worker retries configuration reads independently. Changing the interval leaves cursors, grants, account bindings and pending deliveries intact. Directory refresh, membership checks, Socket Mode, outbound delivery, retries and personal job claims keep independent timing.

The worker scans retained DM history to find fresh replies to older roots, which can be slow under Slack rate limits. It excludes pre-eligibility text from delivery. The routing poller does not download files or forward edit and deletion events.

## Recurring personal collection

Personal collection requires an explicit `config_id` matching the selected Slack workspace. The backend schedules the next job `sync_interval_seconds` after success using that configuration. A grant without a configuration ID cannot run. Rate limits, scan duration and queued work can stretch the interval between updates. The separate service-account poller keeps its own timing and read positions.

The worker posts to `/api/v1/workers/slack/claim` and uses the returned job ID and lease for heartbeat, page and finish operations. Heartbeats run every 60 seconds during reads and rate-limit waits. HTTP 409 stops processing. A lost renewal leaves recovery to lease expiry.

The first pass reads retained history through a fixed cutoff. Later passes send messages created or edited after the last completed cutoff through the new cutoff. The worker still reads older roots and replies to detect edits and fresh replies on old threads. Slack reads can therefore be expensive even when no text changed. Explicit tombstones are forwarded even when Slack supplies only the original timestamp.

The checkpoint belongs to one owner, configuration, workspace, Slack member and ordered channel list. A retry of the same job resumes the acknowledged page and cutoff. A new job starts at the first channel and reuses only the last completed cutoff. A changed scope or missing cutoff starts a full import. Each page carries stable workspace/channel/timestamp record IDs and Slack provenance. The backend assigns private access and versions. Checkpoints advance only after page acknowledgment, including pages with no records. An expired Slack cursor replays the affected history or thread.

Only message text is ingested. File bodies and reactions are excluded. Explicit tombstones generate deletes. Missing history alone cannot distinguish a deletion from retention or lost access, so removals and permission revocation require backend reconciliation. Revoke the retired Slack app credentials if the former bot was installed.
