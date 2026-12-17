# Jarvis Server plan

Planning baseline · 17 December 2026

Jarvis is a Kubernetes application for organization management, central scrapers, source-independent ingestion, Elastic search, and a web AI harness. The harness owns agents and personal MCP connections. A local application such as Murmur can expose standard MCP and submit ingestion messages using the same contracts available to other integrations.

## Components

| Component | Scope |
|---|---|
| Helm | Deploy the management frontend and backend, ingestion service, scraper workloads, and LibreChat. Elastic is a chart dependency enabled by default, with `condition: elastic.enabled` in `Chart.yaml`. Set `elastic.enabled: false` and supply an existing Elastic endpoint when appropriate. Configure HTTPS ingress, workload permissions, and network policies. Scale web/API replicas, scraper workers, and agent workers independently where supported. |
| Organization management | Configure organizational SSO and provide organization-level analytics. |
| MongoDB | Hold organization analytics and Jarvis state such as API keys, OIDC connection parameters, and user settings. LibreChat owns its own persistence. Scrapers and agent jobs own their execution state. |
| Secrets | Define `encryption_key` on the Pydantic `BaseSettings` class. Supply the key through deployment secret configuration. Store sensitive values encrypted in MongoDB and call `decrypt()` at the point of use. Exclude plaintext secrets from logs, telemetry, and persistent writes. |
| Telemetry | Support optional OTLP export of metrics and spans. Organization analytics are held in MongoDB and shown in the management UI. |
| Central scrapers | Schedule configured integrations reachable from Kubernetes. Workers use scoped credentials and advance their source checkpoints after ingestion acknowledges the records. Outlook via delegated Microsoft Graph is an initial candidate. |
| Elastic | Index authorized content with provenance and document permissions. Apply access checks before returning results. Propagate updates, permission changes, and deletes. |
| LibreChat | Provide SSO, named agents, skills, and user-owned MCP configuration. Separate web sessions, agent runs, and durable background jobs. Available models depend on LibreChat provider configuration. Claude is optional. |

### Release packaging and air-gapped installations

Jarvis packages BE, FE and the three Jarvis connectors as local Helm subcharts. Each owns its image pin in `chart/charts/<component>/values.yaml`. CI releases all five images. Enable the connectors independently with `slack.enabled`, `jabber.enabled` and `mattermost.enabled` (all default to false). Slack, Jabber and Mattermost themselves are external services. Never add the messaging platforms as chart dependencies.

CI increments each of the five image patch versions independently. After all five pushes succeed, it stages the new pins, updates the chart versions, bundles the upstream dependencies and publishes the Helm package. The source pins advance after publication.

Before transferring the release to an isolated network, collect the packaged chart and all required images, including upstream images. Mirror them into a registry reachable from the site. Select the namespace at installation and supply ingress, registry, image and network settings through site values. Installation must work without fetching external chart dependencies.

### LiteLLM missing key

When the LiteLLM adapter encounters `NoKeyError`, it checks settings. If a full-access LiteLLM credential is configured, generate a key for the user, store it encrypted, and retry the original request. Otherwise, reply with the settings-configurable message asking the user to supply an API key in their reply. Keep supplied keys out of model inputs and telemetry. An approved principal is required for any agent-to-account mapping. The collective-account wording leaves the account model open.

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

### Agent API and Jabber continuity

Use LibreChat’s documented beta Responses API at `POST /api/agents/v1/responses` to start an agent conversation and append follow-ups. Keep the conversation ID and response IDs distinct. Opt-in background submissions require an Agent API key and transaction-capable MongoDB, such as a replica set. Use a stable inbound message ID as the background submission's idempotency key and poll the stored response for completion. [Agents API](https://www.librechat.ai/docs/features/agents_api) · [Background Responses](https://www.librechat.ai/docs/features/background_responses)

**One chat across Jabber and web is required.** A new Jabber thread must create a chat under the linked user's LibreChat identity and appear in that user's web history. The user must be able to switch surfaces and continue the same conversation with the previous turns from both. Upstream source reviewed on 17 December 2026 shows stored Responses API turns saved as regular agent conversations. Web visibility and two-way continuation remain to be verified on the pinned release. [Response persistence](https://github.com/LibreChat-AI/LibreChat/blob/main/packages/api/src/agents/responses/foreground.ts#L668)

Implement a Jabber adapter and bind the Jabber thread and linked user to the LibreChat conversation ID. LibreChat's built-in channel integration supports Slack. A Responses follow-up uses `previous_response_id`, which identifies a specific assistant message. Reusing the last Jabber response ID after a web reply can fork the conversation. Confirm how the adapter can resolve the head of the intended editable branch before appending each turn. Handle concurrent web and Jabber turns so a stale parent cannot silently fork the conversation. A supported branch lookup and append path is an implementation dependency. [Continuation source](https://github.com/LibreChat-AI/LibreChat/blob/main/packages/api/src/agents/responses/persistence.ts#L176) · [Agent Channels](https://www.librechat.ai/docs/features/agent_channels)

### Per-user skills

Use the beta Agent Management API to create or update user-scoped skills. Create a skill with `POST /api/agents/v1/skills` and write its `SKILL.md` with `PUT /api/agents/v1/skills/{id}/files/{path}`. Each allowlisted machine OIDC client acts as one existing LibreChat user in one tenant, with that user's permissions. Plan provisioning around that identity binding. Configure the intended agent to load the skill and verify that activation behavior on the pinned release. [Skills](https://www.librechat.ai/docs/features/skills) · [Agent Management API](https://www.librechat.ai/docs/features/agents_api)

### Scheduled tasks

Use LibreChat Scheduled Chats for recurring prompts to saved agents where a fresh chat for each run is appropriate. The feature is experimental and opt-in. It supports recurring schedules and custom cron, requires Redis Streams in multi-replica deployments, and can require explicit authorization for unattended MCP calls. The documented public Agents API does not list schedule-management endpoints. If Jarvis needs to manage schedules through an API or append a scheduled turn to an existing Jabber chat, use a Jarvis-owned schedule to invoke Responses through the same conversation routing path. [Scheduled Chats](https://www.librechat.ai/docs/features/scheduled_chats) · [Scheduled Chats configuration](https://www.librechat.ai/docs/configuration/scheduled_chats) · [Agents API](https://www.librechat.ai/docs/features/agents_api)

### Options considered

| Harness | What was considered |
|---|---|
| Open WebUI | Packaged web chat, OIDC, workspace skills, and documented multi-replica deployment. [Scaling](https://docs.openwebui.com/getting-started/advanced-topics/scaling/) · [MCP](https://docs.openwebui.com/features/tools/mcp/) |
| Paperclip | Task-oriented agent orchestration, recurring work, budgets, approvals, and runtime adapters. [Repository](https://github.com/PaperclipAI/paperclip) · [MCP integration](https://github.com/paperclipai/paperclip-docs/blob/main/docs/how-to/add-mcp-server-to-agent.md) |
| Chainlit | A programmable chat framework for a custom harness with application-owned identity, conversation state, and job execution. [Authentication](https://docs.chainlit.io/authentication/header) · [Deployment](https://docs.chainlit.io/deploy/overview) |
| Dify Enterprise | Visual workflow authoring, published agent apps, and enterprise self-hosting. Considered in the initial comparison. [Editions](https://www.dify.ai/) |
| Nod | Personal assistant reference. Its documented self-hosted deployment serves one person per server. [Nod self-hosting](https://nod.n8n.io/docs/deploy/self-host/) |

## Proposed pilot and decisions

- **Week 1.** Pin the LibreChat release and confirm deployment topology, account linking, the Jabber adapter's conversation lookup and append path, skill provisioning, and scheduled task configuration. Confirm the ingestion contract and network route to configured MCP endpoints.
- **Week 2, subject to approval.** Use one named agent, one API-provisioned personal-task skill, one Jabber thread linked to its web chat, one recurring task, one remote MCP endpoint, one central scraper, and one local producer. Use synthetic or explicitly approved data. Proposed owner-selected checks cover user separation, document permissions, interrupted jobs, and safe ingestion retries.
- **Required continuity acceptance case.** Start a new chat from Jabber, open it in the linked user's web chat history, and reply in the web UI. Send a follow-up from Jabber and confirm that it sees the web turn and lands in the same conversation. Open the chat in the web UI again and confirm the Jabber follow-up and its answer are visible. Run this check only if the owner authorizes verification.
- **Capability priorities.** Personal task management, local recording and MCP, meeting coordination, then command mode or voice. Use Jabber for onboarding. Consider Mattermost when multiple channels are needed. OneNote and the broader knowledge and productivity outcomes are backlog. Tetris kickoff and approval decisions were recorded Done. Pilot installation, data access, and verification remain separate owner decisions.

Requirements evidence supplied in the planning thread includes owner note `3AB0FB02A5706E1F0FAC`, Eden’s pilot note `ACC7176E8DAFD7C59E614283C766FDEB`, Albert request `3A64EADAF6C10505ABCA`, and the subsequent owner corrections.

Deployment references [Helm charts](https://helm.sh/docs/topics/charts/) · [Kubernetes autoscaling](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/) · [Elastic document access](https://www.elastic.co/docs/deploy-manage/users-roles/cluster-or-deployment-auth/controlling-access-at-document-field-level) · [MCP transports](https://modelcontextprotocol.io/specification/latest/basic/transports)
