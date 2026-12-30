# Jarvis Server plan

Planning baseline · 17 December 2026

Jarvis is a Kubernetes application for organization management, central scrapers, source-independent ingestion, Elastic search, and a web AI harness. The harness owns agents and personal MCP connections. Alfred uses a dedicated connector for uploads and local MCP configuration.

## Components

| Component | Scope |
|---|---|
| Helm | Deploy the management frontend and backend, ingestion service, scraper workloads, and LibreChat. Elastic is a chart dependency enabled by default, with `condition: elastic.enabled` in `Chart.yaml`. Set `elastic.enabled: false` and supply an existing Elastic endpoint when appropriate. Configure HTTPS ingress, workload permissions, and network policies. Scale web/API replicas, scraper workers, and agent workers independently where supported. |
| Organization management | Configure organizational SSO and provide organization-level analytics. |
| MongoDB | Hold organization analytics and Jarvis state such as API keys and user settings. LibreChat owns its own persistence. Scrapers and agent jobs own their execution state. |
| Secrets | Define `encryption_key` on the Pydantic `BaseSettings` class. Supply the key through deployment secret configuration. Store sensitive values encrypted in MongoDB and call `decrypt()` at the point of use. Exclude plaintext secrets from logs, telemetry, and persistent writes. |
| Telemetry | Support optional OTLP export of metrics and spans. Organization analytics are held in MongoDB and shown in the management UI. |
| Central scrapers | Schedule configured integrations reachable from Kubernetes. Workers use scoped credentials and advance their source checkpoints after ingestion acknowledges the records. Configure Microsoft Graph mail in Connectors. |
| RustFS | Store private originals separately from the owner’s durable workspace. Apply import expiry only to originals. |
| Elasticsearch | Serve text and chronological search. Index content, source identifiers, owner scope, private object key, storage time and expiry. Check current grants before returning data. |
| LibreChat | Provide SSO, named agents, skills, and user-owned MCP configuration. Separate web sessions, agent runs, and durable background jobs. Available models depend on LibreChat provider configuration. Claude is optional. |

### Connector workflows

Users configure connections and choose skills as before. A saved account has its own session, read position and delivery route. A change of credential for the same account preserves progress. On the next real interaction, verify continuity before reusing a chat across an account or server change.

Run [trusted workflows](docs/connector-workflows.md) in the existing server, platform worker and desktop processes. Keep authorization in Jarvis and schedule model-driven work through LibreChat. A worker starts the relevant Python workflow and supplies a scoped session. The local connector implements provider operations and protocol state. A workflow decides when to call those operations, which results to persist and when it is safe to advance a checkpoint.

### Local connector setup

Local Compose starts the five chat connectors by default. Email is opt-in. Administrators configure platform accounts and connection settings in the setup UI. Jarvis services communicate on private listeners without service bearer tokens. Route public API requests to port 8001, connector traffic to BE port 8000 and LibreChat MCP traffic to the dedicated MCP service on port 8000. Reserve BE port 8002 for the MCP service. Keep Jibre private to BE and onboarding. See [connector networking](docs/connector-networking.md).

Each organization can add, edit and remove multiple configurations for each platform, including different service accounts on the same server. Saving activates sending and receiving for that account. Removing it stops both. Each connector processes every saved configuration independently. Use the configuration ID to scope credentials, sessions, cursors, routing, authorization and delivery. Require an explicit selection when a target is ambiguous.

### Personal connections

Users choose an onboarding skill to open the corresponding setup flow in My Connections. Keep personal credentials and connection management private to the owner. The [Alfred requirements](MURMUR-CLIENT-PLAN.md#alfred-requirements) cover device pairing and local Outlook collection. In My Connections, each administrator-defined email configuration has an independent IMAP password, sync state and Allow send switch. SMTP inherits the IMAP password unless the owner supplies a separate one. Both use the signed-in mailbox. Only administrators set hostnames and ports. Service notifications use a separate account.

### Onboarding actions

Recipients choose an offered skill directly from the welcome. Slack and Telegram remove each used button and keep the others in order. Mattermost keeps its native actions. Teams, Jabber and HTML email display clickable skill names. Jarvis asks the signed-in recipient to confirm before acting. A preview, forwarded link or mail scanner cannot select a skill. Plain text keeps the name and message without adding an action URL.

Use [Slack Socket Mode](connector/slack/README.md) for Block Kit actions. Require both the bot token and a separate app-level token with `connections:write` from the same Slack app for every service configuration. Continue polling for messages. Verify the workspace, service configuration, recipient, private channel and original post before consuming a button. Each action lasts 24 hours and submits the onboarding reply at most once. Editing the remaining buttons does not submit another reply.

### Telegram

Use a dedicated [Telegram bot](connector/telegram/README.md) per configuration. Poll the Bot API for private messages. A verified DM or plain `/start` can enroll a walk-in through Default without a domain account. Key standalone identities by organization and numeric Telegram user ID across bots. Keep each bot’s private conversations, polling position and delivery authorization separate. Ignore group and channel updates.

Add one native inline button per onboarding skill. A verified click within 24 hours submits the onboarding reply privately once. Remove the clicked button while preserving the welcome and any remaining buttons. Receive callbacks through long polling.

**My Connections → Link Accounts** lets a signed-in user prove control of the private chat and confirm the Telegram ID. Use the domain account for future linked messages. Keep prior conversations and credentials separate. Reserve `@telegram.jarvis.invalid` for downstream services that require an address. Exclude it from domain identity and email delivery.

### Microsoft Teams

Use a dedicated work account and direct Teams Web HTTP requests for chat messaging. No browser automation, bot or operator app registration. Stop if interactive authentication is required. Teams needs Microsoft cloud connectivity. Administrators select the Teams Web region only in the connector UI. Store `region` with the service configuration and default to `emea`. The other choices are `amer` and `apac`.

### Release packaging and air-gapped installations

Jarvis packages BE, FE, MCP, Jibre, GS and the six Jarvis connectors as local Helm subcharts. Each owns its image pin in `chart/charts/<component>/values.yaml`. CI releases all eleven images. Enable the connectors independently with `slack.enabled`, `jabber.enabled`, `mattermost.enabled`, `teams.enabled`, `telegram.enabled` and `email.enabled` (all default to false). Slack, Jabber, Mattermost, Teams and Telegram themselves are external services. Never add the messaging platforms as chart dependencies.

CI increments each of the eleven image patch versions independently. After all eleven pushes succeed, it stages the new pins, updates the chart versions, bundles the upstream dependencies and publishes the Helm package. The source pins advance after publication.

Before transferring the release to an isolated network, collect the packaged chart and all required images, including upstream images. Mirror them into a registry reachable from the site. Select the namespace at installation and supply ingress, registry, image and network settings through site values. Installation must work without fetching external chart dependencies.

### Personal model credentials

During onboarding, the backend sends the owner’s email to Jibre’s only endpoint, `POST /v1/token`. Jibre resolves the normalized email in MongoDB, creates a missing LibreChat user before first sign-in and issues a native LibreChat access token reusable for 60 seconds. The backend checks the returned owner ID and synchronizes the owner’s credential directly through LibreChat’s native key API. When configured, the provisioning credential can generate a missing personal key. Otherwise direct the user to Jarvis Settings. LibreChat calls LiteLLM directly using the conversation owner’s credential. Keep keys out of conversation records, prompts and telemetry. See [owner inference](docs/owner-inference.md).

## Planned external APIs

The route and field names below are proposals. FastAPIOffline automatically generates and serves the ingestion API documentation.

### Alfred registration and downloads

The frontend serves Windows, macOS and Linux installers from [persistent storage](docs/onboarding.md#publish-alfred-installers). The desktop opens the public Jarvis site with a short-lived `alfred_state` query parameter. The browser keeps pending state in the same tab across OIDC sign-in. The signed-in owner confirms the device before the Alfred connector consumes the state atomically. List and revoke devices under My Connections. Revocation returns permission denied on subsequent device requests without an outbound notification.

For manual pairing the signed-in owner issues a code in My Connections and enters it in Alfred. A code expires after ten minutes. Replacement, cancellation and redemption invalidate it. Keep only the hash and expiry on the organization-scoped owner. Exchange the code over the native client connection without putting it in URLs, chat or application logs.

Alfred stages a replacement credential in the OS vault before redemption or renewal. Reconcile an uncertain response through device status. Rotate after 60 days, with a 90-day lifetime. Rotate existing undated credentials on first contact with an updated Alfred. Credential expiry blocks device authentication without deleting the device or its imported files. Rotation keeps the same device ID and owner. No changes to collector upload credentials or local route tokens.

The [Alfred connector](connector/alfred/README.md) runs in the BE API process. Its registration endpoints use `/api/alfred/`. Keep the controls on localhost. Route remote MCP requests over the paired outbound WebSocket to the local proxy. Do not expose an unauthenticated network listener. Keep personal settings and connection references in `config.json`, credential values in the OS vault and collected data in the configured data folder.

### Alfred uploads

Alfred assigns each completed transcript a stable `metadata.transcript_id` when it enters the local queue. Its value is `alfred-` followed by the 32 lowercase hexadecimal digits of a UUIDv4. The server returns that value in `ids[0]`. The ID identifies the transcript and confers no access. Verify the organization, owner and device on each attempt. Reject reuse with different content. An identical retry can finish a missing private receipt and must leave an existing receipt and conversation intact.

For ordinary files, Alfred sends the full original absolute path in `metadata.original_path`. Jarvis derives a stable artifact ID from the verified organization, owner, paired device and exact path. Editing a file replaces its data and metadata at that ID. A rename or different pairing creates a separate identity. The supplied path is an identifier only and grants no filesystem access.

Alfred persists an increasing `metadata.file_revision` with each staged update. Retry an unconfirmed upload with the same revision and payload. A delayed retry cannot replace a newer revision. Reusing a revision for different contents is a conflict. File uploads do not start a conversation.

Use [one desktop request per completed transcript](MURMUR-CLIENT-PLAN.md#jarvis-changes-required). POST /api/alfred/ingest accepts arrays of metadata and data pairs and returns one result per input in order. Multiple revisions of the same path can return the same ID. POST /api/alfred/transcript calls that same upload function and submits a private inbound Alfred channel message containing the ID, metadata and an instruction to load the appropriate review skill. Avoid skill names and lookups in connector code. Retrieve by ID through owner-scoped Jarvis MCP. Route all local MCP calls through the Alfred connector and local proxy.

### Alfred WebSocket

Alfred opens `/api/alfred/ws` on the public Jarvis origin using the paired device credential. Only the device initiates the connection. The [connector protocol](connector/alfred/README.md) advertises prefixes, keeps local targets and secrets on the desktop and correlates each request with its reply. Use the existing Jarvis MCP server to discover the owner’s devices with `alfred_routes` and relay `tools/list` or `tools/call` with `alfred_call`. Require an exact device ID and advertised prefix. Recheck ownership and revocation for each call.

### Source records and retention

Users can search by topic or ask what arrived during a time interval, including older material imported late. Both use Jarvis MCP `search_conversations`. Supply `query` for text matches or omit it for chronological review. Use UTC storage times in `(after, through]`, keeping the server cutoff fixed across pages. Each call checks the verified organization, owner and current source or device authorization. Keep internal object keys out of MCP results.

Store original messages, mail, file artifacts and transcripts in private RustFS outside the personal workspace. Use Elasticsearch for retrieval, including source and record IDs, searchable content, ownership, private object key, storage time and expiry. MongoDB retains operational state such as configuration, credentials, grants, collector checkpoints and analytics. No MongoDB import collection, per-message metadata or object pointers. Calendar events keep their separate calendar grants and storage.

Assign a single UTC expiry instant to each imported original and its Elasticsearch document. The default retention is 90 days for new imports (`JARVIS_RECORD_RETENTION_DAYS` in Compose and `recordRetentionDays` in Helm). Enforce expiry when reading even if cleanup is delayed. Handle interrupted writes and deletions without exposing unconfirmed originals or advancing a collector past failed work. Keep personal documents and Morning Brief state outside this expiry policy.

### Authorized producer → Jarvis ingestion

**Microsoft Graph mail.** In Connectors → Add connector → Microsoft Graph, an administrator connects the Jarvis mailbox for inbound mail and sending as Jarvis. Support multiple independent configurations. In My Connections, a user selects a configured service, authorizes their own mailbox, chooses whether to allow personal sends and can revoke access. Bind each personal grant to the signed-in Jarvis owner and selected configuration. Keep service and personal credentials, checkpoints and delivery separate. The existing scraper polls configured Graph inboxes. Configure accounts only in Jarvis. Service mail stays separate from personal search. Do not accept a Jarvis user ID in the form. Keep IMAP/SMTP available independently. No calendar access.

The following generic API applies to other producers only.

- **Proposed route** — `POST /api/v1/ingest` over HTTPS, with a scoped producer credential in the authentication header.
- **Request** — A JSON message containing `source_id`, `record_id`, `source_version`, `operation` (`upsert` or `delete`), and `provenance`. An upsert also carries `access` and either `content` or an approved `artifact_ref`. Bind the producer to its allowed sources server-side.
- **Response** — Acknowledge an accepted submission or a duplicate. Distinguish retryable failures from permanent validation or authorization failures. Acknowledgment transfers responsibility for processing to Jarvis. A partial write cannot count as a completed import.
- **Retry behavior** — Use source, record, and version as the idempotency identity. Reject conflicting payloads for the same identity. Apply version ordering so a late update cannot overwrite newer permissions or resurrect a deleted record. Producers advance checkpoints only after acceptance or duplicate acknowledgment.
- **Permissions** — Validate source grants before indexing. Hold records with unresolved permissions out of search. Central scrapers, desktop scrapers, and other authorized sources share this contract.

### Agent harness → configured MCP endpoint

**Jarvis MCP identity boundary.** A user sees one `jarvis` tool server in LibreChat. Route every model-facing Jarvis MCP call through a dedicated MCP service, including turns started by connectors. Authenticate the acting owner on every request before forwarding an operation. The source workload, HTTP Origin and a claimed user ID alone cannot establish ownership. Reject missing, expired, ambiguous or conflicting identity evidence. Discard caller-supplied identity headers and derive the forwarded organization and user from the verified binding. Scope sessions to that owner and recheck authorization in BE. Only the MCP service may reach the trusted forwarding endpoint. Keep Jibre and connector operations unreachable from user-configurable MCP connections.

Users manage sensitive settings from a verified primary DM or a verified interactive LibreChat session. A group message remains PUBLIC even if its answer goes to a private DM. Nonprimary connector requests are also PUBLIC. PUBLIC still requires the owner's credential, organization and current permissions. An authenticated catalog listing can omit turn IDs. Seeing a tool in the catalog does not authorize its use.

Register every handler with a required keyword-only scope in its Python module. The MCP registry controls dispatch and checks scope on each direct and programmatic invocation. Restrictions, agent and schedule management and other sensitive tools require PRIVATE. A prompt, a caller's scope argument and a conversation ID cannot grant it. Keep the MCP-to-BE route on port 8002. Keep connector traffic on 8000 and public traffic on 8001.

Use the [stock controller's turn IDs](https://github.com/danny-avila/LibreChat/blob/v0.8.9/api/server/controllers/agents/request.js#L1600-L1611) to look up the owner's active generation and correlate connector evidence and native schedule runs. Check the exact active receipt, verified sender, private channel and current primary for connector calls. Verify the owner's active interactive chat job independently of the absence of connector records. All authenticated clients using the same interactive endpoint qualify as PRIVATE. The separate remote Agents API does not qualify. Missing, conflicting or unavailable evidence cannot establish PRIVATE. See [MCP configuration](docs/owner-inference.md#private-jarvis-mcp-connection).

Onboarding generates a random credential for each verified owner. BE uses Jibre to authorize a native LibreChat [plugin credential installation](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/api/server/controllers/UserController.js#L181-L256) for `mcp_jarvis`. LibreChat stores the encrypted credential. Jarvis retains only its SHA-256 digest and account binding. The server configuration uses the per-user variable `JARVIS_USER_KEY`. No browser sign-in is needed to provision it.

The dedicated [MCP service](mcp/README.md) authenticates the bearer on each request. It sends a private JSON request to BE at `POST /internal/tools` with the verified binding and personal credential. BE independently checks the credential, organization, active owner and authorization for the requested operation. Neither service trusts an identity header. Keep these requests private and exclude credentials from logs and tool arguments.

BE and connectors communicate directly through their private APIs in both directions. The dedicated MCP service handles the model-facing protocol. BE posts to `/message` and `/onboarding` on Jabber, Teams and Telegram with the selected configuration ID. Keep personal sends distinct from service-account sends.

The harness maintains a standard MCP base URL and authentication header for each user connection. The agent runtime calls that URL directly using the endpoint’s supported remote MCP transport, with Streamable HTTP over HTTPS as the proposed pilot transport. The harness protects the header and applies the correct user’s configuration in interactive and background runs. The endpoint must be reachable from the runtime. Surface offline endpoints as tool availability errors. The Jarvis management app stays outside this request path.

## Selected harness — LibreChat

LibreChat is the chosen web harness. Pin the application and Helm chart releases for the pilot. Deploy web/API replicas with shared MongoDB, Redis Streams, shared file storage where needed, and consistent signing and encryption secrets. The chart can autoscale the web/API pods. Confirm independent scaling of background execution for the pinned release. Confirm user-scoped MCP base URLs and authentication headers in both interactive and unattended runs. [Helm chart](https://www.librechat.ai/docs/local/helm_chart) · [Redis](https://www.librechat.ai/docs/configuration/redis) · [MCP configuration](https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/mcp_servers)

### Optional code execution

Users can run ordinary authorized MCP calls with code execution disabled. For enabled installations, saved agents may request Run Code and select individual MCP tools for programmatic use. Keep Morning Brief working through direct calls when batching is unavailable.

Default to `disabled` in Helm and standalone BE. The local Mac Compose launcher defaults to `nsjail` and supplies the selected mode to BE. Omit interpreter services, credentials, storage and networking in disabled mode. Enable the internal interpreter and dedicated JWT authentication only for `nsjail` or `microvm`. Preserve unrelated LibreChat capabilities. Follow the [manual NsJail volume preparation instructions](README.md#optional-librechat-code-execution).

### Personal storage

Users can save and retrieve private files across chats and scheduled runs. [Storage](skills/jarvis-storage.json) installs automatically on Default. Expose storage_list, storage_read, storage_write and storage_delete through the existing Jarvis MCP server. Keep LibreChat calling LiteLLM directly.

BE resolves relative paths before authorization, rejects traversal outside the private root and adds the verified organization and normalized username. Return relative paths only. Use a private RustFS bucket with persistent storage in Compose and Helm or an external S3 endpoint. Supply the connection to BE through environment variables backed by a Secret in Helm.

### Cohorts and platform mining

OIDC registration comes only from deployment configuration. Jarvis exposes no sign-in configuration page or settings API. Every deployment, including the local environment, requires an administrator group. Grant administrator access only when a valid signed ID token contains that exact group in a well-formed array under `groups`. Missing or invalid groups grant no administrative access. Email links accounts and grants no privileges.

GS publishes all available LDAP group names and IDs to the organization’s MongoDB catalog even with no cohorts. The API reads fresh catalog entries for searchable suggestions in the cohort editor. Each cohort selects one or more groups and stores its own system prompt, Onboarding Message and suggested connections. Use the authenticated OIDC email directly for sign-in. Identify users by organization and normalized email. Require unambiguous connector matches. Administrators can enter IDs manually before sync. GS queries members over LDAPS only for configured groups. Every configured group participates in automatic onboarding. A changed address creates a new identity. Never silently move account bindings. A proactive invitation can precede the first Jarvis or LibreChat sign-in. Persist all monitored group memberships in MongoDB before evaluating newcomers. For each new person or administrator-requested repeat, choose the matching cohort with the lowest priority number. Default (null) selects walk-in onboarding on a new verified DM and can be assigned to skills. It does not trigger an LDAP query or compete with real group matches. Adding Default or replaying old DMs after deletion does not initiate onboarding. Sort only by priority. Equal priorities have no defined winner. Without a match, leave new users eligible for later onboarding. A repeat preserves personal settings and conversation history. Administrators can also copy a template for a verified person awaiting first enrollment. Keep one onboarding conversation per user. Keep observed membership separate from template selection. Keep the cohort ID off the user account. A cohort never grants authorization.

Jarvis exposes one MCP server named `jarvis` at `/api/mcp`. MCP initialization points to installed Jarvis skills. The [Assistant overview](skills/jarvis.json) uses Auto use on Default. Skills such as [Calendar](skills/jarvis-calendar.json) and [Conversations](skills/jarvis-conversations.json) describe how to use its tools. LibreChat supplies the acting owner’s personal credential. The server resolves that binding and authorizes the selected platform. Direct the user to an authenticated Jarvis form for credentials. Encrypt the account details in MongoDB and never put credentials in chat, tool arguments or model context. Use MCP to check status and queue mining for that user and platform.

Interactive and connector turns use the same owner-authorized Jarvis tools. For direct, self and group triggers, pass verified platform, configuration, chat type, sender and recipient separately from the message text. The native skills provide conversation search instructions for web and connector chats. The model controls the tool call. Keep the direct LibreChat-to-LiteLLM connection and omit a separate connector lookup.

### Four independent messaging capabilities

- **Invited chats.** The dedicated Jarvis account receives direct messages and messages in supported chats it joins. Invitations authorize routing only.
- **Direct onboarding.** Automatic and repeat onboarding send one direct welcome through each configured Jarvis service account with a verified recipient. Personal connections and previous chats do not select destinations. The connector resolves the recipient and opens the direct channel without any prior contact on platforms that support it. Telegram requires prior private contact with that bot. Keep each configuration’s direct conversation separate while retaining the user’s onboarding record. Never send the onboarding message to the group or retry an uncertain send automatically.
- **Personal ingestion.** Connecting a personal Slack account starts sync immediately. After each successful pass, schedule the next one using the [admin-configured sync interval](README.md#connector-polling) for that service, preserving progress across jobs. Slack, Mattermost and email workers poll for MongoDB-backed tasks through the backend. Each lease supplies a scoped credential reference, scope and checkpoint. The worker reads the encrypted credentials from MongoDB. Submit authorized records to the backend for Elastic indexing and advance only after acknowledgment. Alfred core pulls from local Jabber and Outlook components.

- **Send as user.** An owner can authorize a supported personal account to send an explicit message under their real platform identity. Keep this separate from Jarvis service messages, invitations and personal ingestion.

### Connector polling

Administrators set [polling intervals](README.md#connector-polling) in each Add and Edit connector form. Expose service polling separately from recurring imports on Slack, Mattermost and IMAP email. Telegram sets its long poll timeout and Jabber its directory refresh interval. Graph applies its sync interval to both mailbox types. Each personal import requires the selected service configuration ID. Reject missing or invalid IDs and interval fields explicitly. A workspace ID alone cannot identify a Slack service. Keep timing changes separate from credentials, routes, cursors and manual actions.

### Send as user

Open **Restrictions** to edit and save outbound rules for your account. Add categories, connections or channels manually. Choose **Drop**, **Ask** or **Allow** independently for **Send as Me** and **Send as 🧞** (Jarvis). Jarvis stores the rules encrypted for the signed-in owner. BE applies saved rules to the next send_message request before contacting a connector.

Each row has a trusted-private-only flag. When evaluating rules, exclude flagged rows unless the calling chat is independently verified as a trusted private chat. On the first verified private onboarding reply, [Onboarding](skills/jarvis-onboarding.json) calls `restrictions_initialize` to create an editable **clear intent** category only if the owner has no saved settings. The skill places it first, limits it to trusted private chats and sets Allow for both senders. Retain existing user choices, including an intentionally empty list. First means display order. It does not override higher-priority scopes or stricter decisions.

The [Intent Classification skill](skills/jarvis-intent-classification.json) separates a send request from a draft or quotation. When no channel or connection rule applies, BE independently classifies the proposal against eligible categories through LiteLLM with the owner’s key. Only verified owner text can establish intent. Clear intent requires an explicit owner instruction or unambiguous assent to that exact proposal. Missing, ambiguous or unrelated context cannot satisfy clear intent. Treat model context as evidence only. It cannot establish chat identity or override a denial. A category has a name and description for comparison with the proposed send. A matching channel overrides connection and category rules. A matching connection overrides categories. Within the highest matching scope, use the strictest decision for the selected sender. Drop outranks Ask, which outranks Allow. For example, a channel set to Ask overrides a connection set to Drop. Two matching categories set to Allow and Drop yield Drop when no channel or connection matches.

Personal connector operations are internal. Follow [Sending Messages](skills/jarvis-sending-messages.json) for explicit outbound requests. No matching rule, unavailable classification or an invalid decision blocks sending.

| Connector | Personal sending |
| --- | --- |
| Slack | Use a [user token with chat:write](https://docs.slack.dev/reference/methods/chat.postMessage/) bound to the verified workspace and sender. |
| Mattermost | Use the owner’s personal session on the exact site after verifying posting rights and identity. |
| Email | Require a separate personal send grant for Microsoft Graph or SMTP submission. Bind From to the verified mailbox. IMAP import alone grants no send permission. |
| Teams, Telegram, Jabber | Leave unavailable with the current service accounts, bot and local import paths. Revisit only with an approved personal sending mechanism. |
| Alfred | A possible future route for a local client such as Outlook. Device pairing or export access alone grants no send permission. |

### Internal connector calls

Jarvis MCP exposes `send_message` with connector configuration ID, channel, text, `as` (me or assistant), reviewed timestamp `at` and optional context. MCP derives trust and owner evidence independently. BE evaluates Restrictions on each call and returns the result, description and matching rule or null to the invoking turn. Ask leaves the message unsent. Private contact with the owner and automatic replies retain their own routing.

BE sends `user_id`, `config_id`, `channel`, `text`, `as` and `at` over private POST /send on port 8091 to standalone connectors. Each checks the authorized identity and reads the destination in both directions since at immediately before submission. A newer message blocks sending. Incomplete evidence also blocks sending, including Telegram Bot API history. A concurrent post can arrive between the read and write. Do not retry an uncertain result.

### Ask forwarding

On Ask outside the verified primary chat, present one private proposal to the primary with sender, destination, exact text, original cutoff and initiating conversation reference. Drop if unreachable or absent. Do not forward an Ask from the primary back to itself. Distinguish a queued request from a delivered one. Keep the proposed text separate from instructions. Forwarding confers no permission to execute.

### Approval replies

Use [Approval Replies](skills/jarvis-approval-replies.json) in the verified primary DM. Match the authenticated owner’s reply to one outstanding proposal. Stop if it cannot be verified or a reissue returns Ask again. Stop on refusal and clarify ambiguity or changes. Only clear assent permits constructing a new call with the original cutoff and fresh authorization, Restrictions and destination checks. Report the result in the calling conversation. No button, stored grant or automatic replay.

### Service email

Route verified direct mail from an enrolled user through LibreChat. Reply privately through the same service configuration and email thread. Confirming an invitation action starts a Getting started turn and routes its answer back to that invitation. Preview alone does nothing. Keep personal imports separate.

### Direct messages and invited groups

Configure a dedicated Jarvis account for each connection. Each connector resolves incoming senders and members before forwarding messages and independently looks up outbound recipients on its platform. Require a unique match in the configured instance. A verified direct message records activity immediately, even before LibreChat sign-in. For a new sender, create the Jarvis user and start onboarding. Use the enrollment message for onboarding only. For agent execution, require an onboarded user with a unique bound LibreChat account. Group chat membership alone cannot establish identity.

For each group message, the connector submits one inbound event with configuration ID, platform, instance, actual channel ID, stable message ID, sender, timestamp, text and authoritative membership. The backend selects every verified onboarded member with routing active for that chat. Apply identical rules to the sender, creator, owner and other members. A sender without an eligible account cannot prevent delivery to eligible members. Ignore service echoes and withhold delivery when membership evidence is incomplete. Recheck access before delivery.

Persist each member’s non-direct chat setting in MongoDB at discovery. Opt-out is the default and starts new chats active. Opt-in starts them inactive. Later policy changes and membership refreshes preserve existing choices. Members can search their own chats, toggle one or apply Enable all or Disable all to a selection. Direct messages retain their existing behavior.

Scope mappings by organization, platform, instance, Jarvis service account, native channel ID and recipient. Cisco direct chats use the peer’s bare JID. Explicitly linked onboarding DMs resume the seeded chat. Otherwise the first eligible message atomically reserves that recipient’s conversation and queues the encrypted turn. Discovery creates no empty conversations. Deduplicate retries per event and recipient so partial delivery can resume safely. A thread or command cannot change the destination.

Each recipient gets independent history and their own prompt, copied onboarding default, safety instructions, tools and personal LiteLLM key. Never copy messages, summaries or attachments between owners or channels. Preserve original sender attribution separately from conversation ownership. The onboarding worker authorizes each turn, checks the owner ID returned by Jibre and uses the native 60-second token to send a stable message ID and frozen conversation head directly to the LibreChat agent API. LibreChat writes both turns. Relay only the result of a verified connector turn, including a safe notice for generation errors such as HTTP 429. Never forward answers generated directly in the LibreChat UI. Reply to a one-to-one message in the original DM and thread using the same service account. For group messages, send each eligible member’s result privately through their primary Jarvis connection, including the sender’s. Never post an answer in the group. Suppress echoes and duplicate sends. See [channel routing](docs/channel-routing.md).

The verified activation DM selects the user’s primary Jarvis connection. Users can change it in My connections. When the primary is definitively unreachable, clear it. Without a primary, deliver private results across eligible onboarding routes and let the next verified DM select the primary. Do not repeat uncertain sends.

Rotating credentials on the same service account preserves the primary selection, conversation and read position. Saving an edit updates configuration only. It sends no messages and makes no verification requests. After a server or service account change, the next message that needs the existing DM triggers verification of the chat, user identity and available message evidence before resuming. It does not create a DM or send a message to verify continuity. A matching channel ID alone is insufficient. If a real delivery reports that the primary chat does not exist, clear the affected primary and send the answer through all eligible default DMs. The same service may resolve a fresh DM if the chat disappeared but the recipient is still reachable. Exclude a service that definitively rejects the recipient. Continue using default DMs until the user responds. A missing source post or thread does not prove that its chat is gone. Ambiguous evidence does not authorize a transfer or broadcast.

### Jabber delivery isolation

Each Jabber configuration shares its own dedicated Jarvis account session between direct messages and authorized service-account sends. The service account archive may recover missed messages when Cisco supports XMPP Message Archive Management. Never sign in to personal accounts on the server. Alfred handles local call recording and transcription. The older standalone export importer is outside the new desktop scope. This is independent of routing incoming messages addressed to Jarvis.

### Group-scoped resource library

Publish only skills, agents and prompt templates. An administrator assigns eligible OIDC group IDs to a resource. Default option and push rules reach all users during onboarding. They confer no LDAP membership or access to unrelated resources. Keep publication and administration behind separate administrator authorization. An administrator using the ordinary library follows the same membership checks as any other reader.

Resolve current group membership independently on every catalog list, detail and pull, including direct requests by ID. Bind evidence to the authenticated issuer and subject. Reject unavailable or ambiguous evidence. Never use onboarding history, a saved group assignment or browser-supplied group names to authorize access. Keep membership out of stored copies and request logs.

For each allowed group, choose Available in UI, Auto install, Highlight in onboarding or Auto use. The last three modes add missing personal copies during initial and repeat onboarding. Only Highlight in onboarding enables and requires a message. Install the skill before sending its welcome message. Auto install and Auto use are silent. Auto use also sets LibreChat’s native alwaysApply flag without replacing personal edits. A button or confirmed link submits `Onboard skill <name>` as a normal LibreChat user turn. Keep typed replies unchanged. Replies never install skills. For each skill, the lowest numeric priority among matching rows determines the action. An unconfigured Default option or push comes last. A winning pull row grants catalog access only and suppresses the onboarding action.

Skills live in the owner’s native LibreChat account. Agents and prompt templates remain independent Jarvis copies. Source edits, withdrawal or leaving a group affect future catalog requests. Existing personal resources stay in place. See the [resource library](docs/resource-library.md).

### Per-user skills

Open **Resources** to compare the available catalog with the signed-in owner’s native LibreChat skills. Match by native name. Add a missing skill, show a matching skill as current and offer an explicit pull when the content checksums differ. Auto-push adds missing skills only. A personal edit stays intact until the owner chooses to replace it.

Use the verified owner’s short-lived Jibre authorization with [LibreChat’s native skills API](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/api/server/routes/skills.js). Check ownership independently of the visibility of shared entries. Do not grant access by matching a display name alone. Connector turns use the native skill catalog and leave code execution to the configured runtime. Installation and [per-turn activation](https://www.librechat.ai/docs/features/skills) are separate. Installing a skill does not start a scheduler or provision a sandbox.

### Meeting coordination

The [Meeting Coordination skill](skills/meeting-coordination.json) proposes up to three times and shows whose availability is unknown. The owner chooses a time and approves the invitation. Recheck the provider before booking. If an authorized calendar tool is unavailable, offer a draft and mark the meeting unbooked.

### Calendar

Open **Calendar** to browse the owner's private calendar. The tab is read-only. Show recurring, private and all-day indicators immediately. Details include the source calendar, local times, original time zone, location, description, importance, sensitivity, recurrence, organizer, invitees with roles and responses, availability, reminders, categories, online meeting details and all other supplied Outlook properties. Display these as labeled values. Preserve unknown flag names, false values and zero values. The [Calendar skill](skills/jarvis-calendar.json) documents the MCP contract. Its stored JSON selects Auto install. No code assigns skills by name.

Use `GET /api/v1/calendar/events?start=…&end=…` with offset-aware timestamps for the displayed range, including visible days outside the current month. BE queries MongoDB within the signed-in organization and owner. Return only stored events where `start < rangeEnd AND end > rangeStart`. A recurring flag does not extend an event's interval. Keep calendars out of Elasticsearch and general search.

- In My Connections, let the owner select source calendars, see sync coverage and freshness, and revoke each connection. Jarvis manages the owner's stored calendar through MCP. Only Alfred's `alfred-outlook_calendar` integration applies edits to Outlook. The provider remains authoritative. Email does not use CalDAV and mailbox access alone gives no calendar access.
- Store each supplied event directly in MongoDB `calendar_events`. Encrypt event details and provider flags. Retain the original time zone, recurrence information and exception identifiers when present. Neither the backend nor the viewer expands recurrence rules. An event spanning multiple visible dates remains one record.
- Track encrypted provider cursors, covered dates and last successful sync per source calendar in `calendar_sync`. Apply additions, moves, exceptions and cancellations before advancing the cursor. On a cursor reset, rebuild coverage from the provider. Missing or stale coverage means unknown availability. A successful empty day means free.
- Derive organization and owner from the authenticated session on every read and write. Check current source grants before querying. Exclude other users' calendars even for administrators. Revoke access immediately on disconnect and remove the affected records and cursors. Include both collections in synchronous user deletion.

Alfred Outlook expands recurring meetings before upload over a rolling window from one year ago through one year ahead. Periodically sync each dated item with its recurring flag and occurrence identity. MCP edits and Outlook write-back affect only that individual item. No series or future-occurrence operations. For Outlook changes, relevant skills call the alfred-outlook_calendar MCP through the Alfred proxy with the source revision and requested changes. Report the result directly. Do not queue edits or show a pending status. The MCP surface covers listing calendars, querying events, reading an event, creating, updating, moving, responding, cancelling and deleting. Calendar sync and provider booking require runtime support. Importing the skill supplies instructions only.

### Morning Brief

On explicit selection of [Task Management](skills/task-management.json), follow [Localize](skills/jarvis-localize.json) and [Scheduled Tasks](skills/jarvis-scheduled-tasks.json) to set up one native LibreChat schedule. Follow [Agents](skills/jarvis-agents.json) to reuse or create an owned agent. Resolve timezone, workdays and holiday calendar. Ask for missing information. Default to 08:00 local time. Reuse the same schedule on repeated setup. Run the brief in a fresh chat and skip nonworking dates. No Jarvis schedule worker. Importing a skill alone does not create a schedule.

Use [Storage](skills/jarvis-storage.json) to read and conditionally replace `morning-brief/state.json`. Keep `reviewedThrough` and `tasks` in the same JSON document. Transcript Review merges confirmed actions without changing the checkpoint. Refresh previously saved schedule prompts by repeating setup.

1. Load the owner’s full task list and last successful review timestamp. Call `search_conversations` without a query, with `after` set to the checkpoint. On confirmed absence initialize an empty list. Without a checkpoint omit after to review retained history. Otherwise BE bounds the interval by retention. Disclose expiry warnings and keep saved tasks. Expiry alone allows checkpoint advancement after a complete review. Use the returned through timestamp as the cutoff.
2. Pass each `next_cursor` as `cursor` until exhausted for the same interval. Require a complete final page before advancing the checkpoint. Review authorized records, including late imports, conversations, email, files, calendar data and [transcript actions](skills/transcript-review.json). Use storage time so older events imported today are included. Ranked search alone cannot establish complete coverage.
3. Reconcile new evidence with the full list. Add new commitments, update changed items, and close or reopen tasks only on clear evidence. Preserve untouched open items and their sources.
4. Save the updated list and checkpoint together after a complete review. Leave the checkpoint unchanged on incomplete reads or failed saves. Records arriving after the cutoff belong to the next run.
5. Send the full updated open list, including unchanged items. Freeze its count before delivery.

The scheduled agent calls Jarvis MCP `contact_user` sequentially for 🌅 Morning Brief START, one short message per task with its source, then 🏁 Morning Brief FINISH. Both markers show the same count. For zero tasks send both markers. Identify partial results and distinguish total source failure from zero tasks. Wait for each acceptance and report any interruption in the scheduled chat. Do not repeat uncertain sends.

### Private contact as Jarvis

`contact_user({"text":"Your brief is ready"})` sends as Jarvis to the verified MCP owner. Use the current primary by default and eligible private onboarding routes when there is no primary. Optional `connector` and `channel` select an exact service configuration or unambiguous platform and an existing verified private DM, respectively. For email, specify connector `email` for SMTP, `graph` for Microsoft Graph or the exact service configuration ID and omit channel. Use only the verified owner’s address. Explicit selectors must match one authorized destination together. Reject ambiguity, groups and foreign routes. No model-supplied recipient, personal sender credentials or automatic relay of LibreChat responses. A queued result acknowledges acceptance only. See [routing details](docs/channel-routing.md#private-contact-from-jarvis-mcp).

### Scheduled tasks

Managing schedules requires PRIVATE regardless of the scheduled run's scope. Pass `private: true` to `schedule_upsert` for Jarvis RSI and `private: false` for Morning Brief. Omission means false. Check `schedule_list` for the effective flag. PUBLIC tasks can review the owner's accessible records, maintain Morning Brief state and contact the owner privately.

Store private approval against the organization, Jarvis owner, LibreChat owner, native schedule ID, approved revision and definition hash. Match the [reserved run conversation](https://github.com/danny-avila/LibreChat/blob/v0.8.9/packages/api/src/schedules/fire.ts#L468-L534) to the running schedule and recheck the approved definition for each private operation. An external change invalidates private access until approved again. The native scheduler owns execution. Keep optional mcpConsent disabled.

The repository pins LibreChat v0.8.9. [Helm defaults](chart/values.yaml) and Compose enable native schedules. Native scheduled conversations require schedule access, creation permission and a saved agent. Each run starts a fresh conversation with a fixed prompt. The built-in weekdays choice is Monday through Friday. Use a custom schedule for other weeks and check holidays separately.

The [v0.8.9 server](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/api/server/index.js) mounts [authenticated schedule routes](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/api/server/routes/schedules.js), including `POST /api/schedules` and `PATCH /api/schedules/:id`. These are internal UI endpoints, separate from the public Agents API. A user can create a schedule in LibreChat’s schedule editor when enabled. Jarvis MCP uses these routes as the verified owner. Use `schedule_list` to inspect schedules and saved agents, `agent_create` when a saved agent is needed and `schedule_upsert` for any recurring prompt, including Morning Brief during onboarding. Confirm the next run from the native response.

[Scheduled Chats](https://www.librechat.ai/docs/features/scheduled_chats) require [configuration](https://www.librechat.ai/docs/configuration/scheduled_chats) including Redis Streams for multiple replicas and a durable checkpointer for pausing agents. The optional scheduled MCP consent feature grants read-only, time-limited access. [LibreChat v0.8.9 checks enrollment](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/packages/api/src/schedules/authorization/execution.ts#L146-L192) before applying that policy. Keep contact_user classified as a write. If approval or policy prevents the call, report it in the scheduled conversation.

### Options considered

| Harness | What was considered |
|---|---|
| Open WebUI | Packaged web chat, OIDC, workspace skills, and documented multi-replica deployment. [Scaling](https://docs.openwebui.com/getting-started/advanced-topics/scaling/) · [MCP](https://docs.openwebui.com/features/tools/mcp/) |
| Paperclip | Task-oriented agent orchestration, recurring work, budgets, approvals, and runtime adapters. [Repository](https://github.com/PaperclipAI/paperclip) · [MCP integration](https://github.com/paperclipai/paperclip-docs/blob/main/docs/how-to/add-mcp-server-to-agent.md) |
| Chainlit | A programmable chat framework for a custom harness with application-owned identity, conversation state, and job execution. [Authentication](https://docs.chainlit.io/authentication/header) · [Deployment](https://docs.chainlit.io/deploy/overview) |
| Dify Enterprise | Visual workflow authoring, published agent apps, and enterprise self-hosting. Considered in the initial comparison. [Editions](https://www.dify.ai/) |
| Nod | Personal assistant reference. Its documented self-hosted deployment serves one person per server. [Nod self-hosting](https://nod.n8n.io/docs/deploy/self-host/) |

## Proposed pilot and decisions

- Provision directory access and pin the exact LibreChat owner and native accounts for each organization and normalized email. Keep protocol-specific checks at the authentication and Jibre boundaries.
- With owner approval, check new membership, duplicate reconciliation, removal, separate user accounts, onboarding prompts, credential isolation and queue retries using synthetic data. Keep messaging simulations and pilot access on hold until requested.

Requirements evidence supplied in the planning thread includes owner note `3AB0FB02A5706E1F0FAC`, Eden’s pilot note `ACC7176E8DAFD7C59E614283C766FDEB`, Albert request `3A64EADAF6C10505ABCA`, and the subsequent owner corrections.

Deployment references [Helm charts](https://helm.sh/docs/topics/charts/) · [Kubernetes autoscaling](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/) · [Elastic document access](https://www.elastic.co/docs/deploy-manage/users-roles/cluster-or-deployment-auth/controlling-access-at-document-field-level) · [MCP transports](https://modelcontextprotocol.io/specification/latest/basic/transports)
