# Jarvis Server plan

Planning baseline · 17 December 2026

Jarvis is a Kubernetes application for organization management, central scrapers, source-independent ingestion, Elastic search, and a web AI harness. The harness owns agents and personal MCP connections. A local application such as Murmur can expose standard MCP and submit ingestion messages using the same contracts available to other integrations.

## Components

| Component | Scope |
|---|---|
| Helm | Deploy the management frontend and backend, ingestion service, scraper workloads, and LibreChat. Elastic is a chart dependency enabled by default, with `condition: elastic.enabled` in `Chart.yaml`. Set `elastic.enabled: false` and supply an existing Elastic endpoint when appropriate. Configure HTTPS ingress, workload permissions, and network policies. Scale web/API replicas, scraper workers, and agent workers independently where supported. |
| Organization management | Configure organizational SSO and provide organization-level analytics. |
| MongoDB | Hold organization analytics and Jarvis state such as API keys and user settings. LibreChat owns its own persistence. Scrapers and agent jobs own their execution state. |
| Secrets | Define `encryption_key` on the Pydantic `BaseSettings` class. Supply the key through deployment secret configuration. Store sensitive values encrypted in MongoDB and call `decrypt()` at the point of use. Exclude plaintext secrets from logs, telemetry, and persistent writes. |
| Telemetry | Support optional OTLP export of metrics and spans. Organization analytics are held in MongoDB and shown in the management UI. |
| Central scrapers | Schedule configured integrations reachable from Kubernetes. Workers use scoped credentials and advance their source checkpoints after ingestion acknowledges the records. Outlook via delegated Microsoft Graph is an initial candidate. |
| Elastic | Index authorized content with provenance and document permissions. Apply access checks before returning results. Propagate updates, permission changes, and deletes. |
| LibreChat | Provide SSO, named agents, skills, and user-owned MCP configuration. Separate web sessions, agent runs, and durable background jobs. Available models depend on LibreChat provider configuration. Claude is optional. |

### Local connector setup

Local Compose starts all four connectors by default. Administrators configure platform accounts and connection settings in the setup UI. The deployment supplies credentials for internal service communication.

Each organization can add, edit and remove multiple configurations for each platform, including different service accounts on the same server. Saving activates sending and receiving for that account. Removing it stops both. Each connector processes every saved configuration independently. Use the configuration ID to scope credentials, sessions, cursors, routing, authorization and delivery. Require an explicit selection when a target is ambiguous.

### Microsoft Teams

Use a dedicated work account and direct Teams Web HTTP requests for chat messaging. No browser automation, bot or operator app registration. Stop if interactive authentication is required. Teams needs Microsoft cloud connectivity. Administrators select the Teams Web region only in the connector UI. Store `region` with the service configuration and default to `emea`. The other choices are `amer` and `apac`.

### Release packaging and air-gapped installations

Jarvis packages BE, FE, Jibre, GS and the four Jarvis connectors as local Helm subcharts. Each owns its image pin in `chart/charts/<component>/values.yaml`. CI releases all eight images. Enable the connectors independently with `slack.enabled`, `jabber.enabled`, `mattermost.enabled` and `teams.enabled` (all default to false). Slack, Jabber, Mattermost and Teams themselves are external services. Never add the messaging platforms as chart dependencies.

CI increments each of the eight image patch versions independently. After all eight pushes succeed, it stages the new pins, updates the chart versions, bundles the upstream dependencies and publishes the Helm package. The source pins advance after publication.

Before transferring the release to an isolated network, collect the packaged chart and all required images, including upstream images. Mirror them into a registry reachable from the site. Select the namespace at installation and supply ingress, registry, image and network settings through site values. Installation must work without fetching external chart dependencies.

### Personal model credentials

During onboarding, the backend sends the owner’s email to Jibre’s only endpoint, `POST /v1/token`. Jibre resolves the normalized email in MongoDB, creates a missing LibreChat user before first sign-in and issues a native LibreChat access token reusable for 60 seconds. The backend checks the returned owner ID and synchronizes the owner’s credential directly through LibreChat’s native key API. When configured, the provisioning credential can generate a missing personal key. Otherwise direct the user to Jarvis Settings. LibreChat calls LiteLLM directly using the conversation owner’s credential. Keep keys out of conversation records, prompts and telemetry. See [owner inference](docs/owner-inference.md).

## Planned external APIs

The route and field names below are proposals. FastAPIOffline automatically generates and serves the ingestion API documentation.

### Authorized producer → Jarvis ingestion

- **Proposed route** — `POST /api/v1/ingest` over HTTPS, with a scoped producer credential in the authentication header.
- **Request** — A JSON message containing `source_id`, `record_id`, `source_version`, `operation` (`upsert` or `delete`), and `provenance`. An upsert also carries `access` and either `content` or an approved `artifact_ref`. Bind the producer to its allowed sources server-side.
- **Response** — Acknowledge an accepted submission or a duplicate. Distinguish retryable failures from permanent validation or authorization failures. Acknowledgment transfers responsibility for processing to Jarvis. An accepted record may await indexing.
- **Retry behavior** — Use source, record, and version as the idempotency identity. Reject conflicting payloads for the same identity. Apply version ordering so a late update cannot overwrite newer permissions or resurrect a deleted record. Producers advance checkpoints only after acceptance or duplicate acknowledgment.
- **Permissions** — Validate source grants before indexing. Hold records with unresolved permissions out of search. Central scrapers, desktop scrapers, and other authorized sources share this contract.

### Agent harness → configured MCP endpoint

The harness maintains a standard MCP base URL and authentication header for each user connection. The agent runtime calls that URL directly using the endpoint’s supported remote MCP transport, with Streamable HTTP over HTTPS as the proposed pilot transport. The harness protects the header and applies the correct user’s configuration in interactive and background runs. The endpoint must be reachable from the runtime. Surface offline endpoints as tool availability errors. The Jarvis management app stays outside this request path.

## Selected harness — LibreChat

LibreChat is the chosen web harness. Pin the application and Helm chart releases for the pilot. Deploy web/API replicas with shared MongoDB, Redis Streams, shared file storage where needed, and consistent signing and encryption secrets. The chart can autoscale the web/API pods. Confirm independent scaling of background execution for the pinned release. Confirm user-scoped MCP base URLs and authentication headers in both interactive and unattended runs. [Helm chart](https://www.librechat.ai/docs/local/helm_chart) · [Redis](https://www.librechat.ai/docs/configuration/redis) · [MCP configuration](https://www.librechat.ai/docs/configuration/librechat_yaml/object_structure/mcp_servers)

### Cohorts and platform mining

OIDC registration comes only from deployment configuration. Jarvis exposes no sign-in configuration page or settings API. Every deployment, including the local environment, requires an administrator group. Grant administrator access only when a valid signed ID token contains that exact group in a well-formed array under `groups`. Missing or invalid groups grant no administrative access. Email links accounts and grants no privileges.

GS publishes all available LDAP group names and IDs to the organization’s MongoDB catalog even with no cohorts. The API reads fresh catalog entries for searchable suggestions in the cohort editor. Each cohort selects one or more groups and stores its own system prompt, Onboarding Message and suggested connections. Use the authenticated OIDC email directly for sign-in. Identify users by organization and normalized email. Require unambiguous connector matches. Administrators can enter IDs manually before sync. GS queries members over LDAPS only for configured groups. Every configured group participates in automatic onboarding. A changed address creates a new identity. Never silently move account bindings. A proactive invitation can precede the first Jarvis or LibreChat sign-in. Persist all monitored group memberships in MongoDB before evaluating newcomers. For each new person or administrator-requested repeat, choose the matching cohort with the lowest priority number. Default (null) is for replies to new verified walk-in DMs only. It does not trigger an LDAP query or compete with real group matches. Adding Default or replaying old DMs after deletion does not initiate onboarding. Sort only by priority. Equal priorities have no defined winner. Without a match, leave new users eligible for later onboarding. A repeat preserves personal settings and conversation history. Administrators can also copy a template for a verified person awaiting first enrollment. Keep one onboarding conversation per user. Keep observed membership separate from template selection. Keep the cohort ID off the user account. A cohort never grants authorization.

The onboarding conversation uses the Jarvis MCP server at /api/mcp. LibreChat authenticates the call and supplies its signed-in user identity. The server resolves that binding and authorizes the selected platform. Direct the user to an authenticated Jarvis form for credentials. Encrypt the account details in MongoDB and never put credentials in chat, tool arguments or model context. Use MCP to check status and queue mining for that user and platform.

### Three independent messaging capabilities

- **Invited chats.** The dedicated Jarvis account receives direct messages and messages in supported chats it joins. Invitations authorize routing only.
- **Direct onboarding.** Automatic and repeat onboarding send one direct welcome through each configured Jarvis service account with a verified recipient. Personal connections and previous chats do not select destinations. The connector resolves the recipient and opens the direct channel without any prior contact. Keep each configuration’s direct conversation separate while retaining the user’s onboarding record. Never send the onboarding message to the group or retry an uncertain send automatically.
- **Personal ingestion.** Slack and Mattermost workers poll for MongoDB-backed tasks through the backend. Each lease supplies the configured user’s credentials, scope and checkpoint. Submit authorized records to the backend for Elastic indexing and advance only after acknowledgment. Jabber personal imports use Alfred.

### Direct messages and invited groups

Configure a dedicated Jarvis account for each connection. Each connector resolves incoming senders and members before forwarding messages and independently looks up outbound recipients on its platform. Require a unique match in the configured instance. A verified direct message records activity immediately, even before LibreChat sign-in. For a new sender, create the Jarvis user and start onboarding. Retain the first message until the owner binding is ready. For agent execution, require an onboarded user with a unique bound LibreChat account. Group chat membership alone cannot establish identity.

For each group message, the connector submits one inbound event with configuration ID, platform, instance, actual channel ID, stable message ID, sender, timestamp, text and authoritative membership. The backend selects every verified onboarded member with routing active for that chat. Apply identical rules to the sender, creator, owner and other members. A sender without an eligible account cannot prevent delivery to eligible members. Ignore service echoes and withhold delivery when membership evidence is incomplete. Recheck access before delivery.

Persist each member’s non-direct chat setting in MongoDB at discovery. Opt-out is the default and starts new chats active. Opt-in starts them inactive. Later policy changes and membership refreshes preserve existing choices. Members can search their own chats, toggle one or apply Enable all or Disable all to a selection. Direct messages retain their existing behavior.

Scope mappings by organization, platform, instance, Jarvis service account, native channel ID and recipient. Cisco direct chats use the peer’s bare JID. Explicitly linked onboarding DMs resume the seeded chat. Otherwise the first eligible message atomically reserves that recipient’s conversation and queues the encrypted turn. Discovery creates no empty conversations. Deduplicate retries per event and recipient so partial delivery can resume safely. A thread or command cannot change the destination.

Each recipient gets independent history and their own prompt, copied onboarding default, safety instructions, tools and personal LiteLLM key. Never copy messages, summaries or attachments between owners or channels. Preserve original sender attribution separately from conversation ownership. The onboarding worker authorizes each turn, checks the owner ID returned by Jibre and uses the native 60-second token to send a stable message ID and frozen conversation head directly to the LibreChat agent API. LibreChat writes both turns. Relay only the result of a verified connector turn, including a safe notice for generation errors such as HTTP 429. Never forward answers generated directly in the LibreChat UI. Reply to a one-to-one message in the original DM and thread using the same service account. For group messages, send each eligible member’s result privately through their primary Jarvis connection, including the sender’s. Never post an answer in the group. Suppress echoes and duplicate sends. See [channel routing](docs/channel-routing.md).

The verified activation DM selects the user’s primary Jarvis connection. Users can change it in My connections. When the primary is definitively unreachable, clear it. Without a primary, deliver private results across eligible onboarding routes and let the next verified DM select the primary. Do not repeat uncertain sends.

Rotating credentials on the same service account preserves the primary selection, conversation and read position. Saving an edit updates configuration only. It sends no messages and makes no verification requests. After a server or service account change, the next message that needs the existing DM triggers verification of the chat, user identity and available message evidence before resuming. It does not create a DM or send a message to verify continuity. A matching channel ID alone is insufficient. If a real delivery reports that the primary chat does not exist, clear the affected primary and send the answer through all eligible default DMs. The same service may resolve a fresh DM if the chat disappeared but the recipient is still reachable. Exclude a service that definitively rejects the recipient. Continue using default DMs until the user responds. A missing source post or thread does not prove that its chat is gone. Ambiguous evidence does not authorize a transfer or broadcast.

### Jabber delivery isolation

Each Jabber configuration shares its own dedicated Jarvis account session between direct messages and authorized MCP sends. The service account archive may recover missed messages when Cisco supports XMPP Message Archive Management. Never sign in to personal accounts on the server. Alfred reads selected personal exports locally and sends them to /api/v1/alfred/jabber/records using an upload-only token. This is independent of routing incoming messages addressed to Jarvis.

### Group-scoped resource library

Publish only skills, agents and prompt templates. An administrator assigns eligible OIDC group IDs to a resource. Keep publication and administration behind separate administrator authorization. An administrator using the ordinary library follows the same membership checks as any other reader.

Resolve current group membership independently on every catalog list, detail and pull, including direct requests by ID. Bind evidence to the authenticated issuer and subject. Reject unavailable or ambiguous evidence. Never use onboarding history, a saved group assignment or browser-supplied group names to authorize access. Keep membership out of stored copies and request logs.

A pull takes a snapshot in the caller’s account. Source edits, withdrawal or leaving a group affect future catalog requests. Existing personal copies remain independent. No subscription, synchronization job or ongoing source link is needed. See the [resource library](docs/resource-library.md).

### Per-user skills

Use the beta Agent Management API to create or update user-scoped skills. Create a skill with `POST /api/agents/v1/skills` and write its `SKILL.md` with `PUT /api/agents/v1/skills/{id}/files/{path}`. Each allowlisted machine OIDC client acts as one existing LibreChat user in one tenant, with that user's permissions. Plan provisioning around that identity binding. Configure the intended agent to load the skill and verify that activation behavior on the pinned release. [Skills](https://www.librechat.ai/docs/features/skills) · [Agent Management API](https://www.librechat.ai/docs/features/agents_api)

### Scheduled tasks

Use LibreChat Scheduled Chats for recurring prompts to saved agents where a fresh chat for each run is appropriate. The feature is experimental and opt-in. It supports recurring schedules and custom cron, requires Redis Streams in multi-replica deployments, and can require explicit authorization for unattended MCP calls. The documented public Agents API does not list schedule-management endpoints. If Jarvis needs to manage schedules through an API use a Jarvis-owned schedule to invoke Responses in LibreChat. [Scheduled Chats](https://www.librechat.ai/docs/features/scheduled_chats) · [Scheduled Chats configuration](https://www.librechat.ai/docs/configuration/scheduled_chats) · [Agents API](https://www.librechat.ai/docs/features/agents_api)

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
