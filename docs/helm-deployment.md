# Site configuration

1. Copy [the offline example](../chart/site.example.yaml) to a private values file. Set `global.imagePrefix` to the internal registry and project with a trailing slash. For a different layout set a component's `image.prefix`, `image.repository`, `image.tag` and optional `image.pullPolicy`. An empty prefix permits a fully qualified repository. Supply registry credentials via `imagePullSecrets`, `librechat.imagePullSecrets` and each Elastic node set's pod template. Set `librechat.image.registry`, repository and tag separately. Set `elastic.image` to the full mirrored image reference matching `elastic.version`. Helm replaces lists in overlays, so preserve the complete node set when changing it.
2. Configure both ingress resources with controller-specific classes, annotations, TLS, routes and HTTPS origins, or disable them in favor of the site's gateway. Leave the class blank to use the cluster default. Set `publicUrl` for a gateway-managed origin. Preserve /api and / upstream, rewriting at the gateway if necessary. Set LibreChat DOMAIN_CLIENT and DOMAIN_SERVER to its public HTTPS origin. Ensure streaming and HTTPS redirects, and exclude credentials and callback query strings from logs. Replace `network.ingressFrom` with the actual gateway peers. The default permits same-namespace pods only. For site-managed policies disable `network.enabled`. The chart retains the bundled RustFS, Jibre and MCP policies and the BE and connector ingress rules. To restrict destinations, replace generated rules using `network.egressByComponent`. Explicitly retain required DNS and internal endpoints.
3. Provide a transaction-capable MongoDB replica set with separate Jarvis and LibreChat databases, dedicated principals and encrypted connections. Provide a persistent Redis Streams service with TLS and authentication for LibreChat. Provision a shared ReadWriteMany PVC named jarvis-chat-uploads in the release namespace, writable by LibreChat UID 1000, group 2000. The subchart provisions its own shared image volume. Back up databases and files together with their encryption keys.
4. For bundled search configure [ECK namespace scope and cluster ownership](../README.md#bundled-elasticsearch) in the same release. The eck-elasticsearch dependency defaults to a private HTTP API. Elasticsearch node transport retains its own TLS. If the site requires HTTPS on the bundled API, set `elastic.http.tls.selfSignedCertificate.disabled: false` to use the ECK certificate. Only HTTPS connections mount a CA bundle. Bootstrap with workloads.be.replicas, workloads.indexer.replicas and workloads.scraper.replicas set to zero if the cluster must exist before issuing keys. Issue the [scoped search keys](#import-storage-and-search), then restore replicas. Never pass the elastic superuser to a workload. For existing search set elastic.enabled=false and externalElasticUrl to a trusted HTTP or HTTPS origin. Set elasticCA.secret and elasticCA.key for a private external CA. Use workload extraVolumes, extraVolumeMounts and env for other private trust bundles.
5. Precreate the following Kubernetes Secrets through the site's secret manager. Keep plaintext out of Helm values and release metadata. Use encryption at rest and restrict access to Secrets and pod exec. Restart affected workloads after rotation.

| Default Secret | Required contents |
| --- | --- |
| jarvis-api, jarvis-indexer, jarvis-scraper, jarvis-onboarding | Each needs MONGO_URL and ENCRYPTION_KEY (same stable Fernet key). Use separate database grants. Match ORG_ID across workloads. Supply a distinct scoped ELASTIC_API_KEY to each of the API, indexer and scraper. Keep search and S3 credentials out of onboarding. |
| jarvis-api | Add PRODUCERS as JSON grants for authenticated external producers, optional SKILL_CLIENTS for the separate machine-authenticated management API, HTTP or HTTPS LITELLM_URL for key provisioning and outbound category classification and optional LITELLM_MASTER_KEY for provisioning. Supply `CONNECTOR_CREDENTIAL_KEYS` as a JSON object mapping each enabled platform, including email, to a distinct random key of at least 32 ASCII characters. Administrators configure Jabber servers in Overview → Connectors, where destination safety checks apply. Enter the public Mattermost URL and dedicated token there as well. Ensure both API and connector can reach the Mattermost URL. Register the management callback at /api/v1/auth/callback. |
| jarvis-scraper | Run the scraper for [Microsoft Graph mail](#microsoft-graph-mail). Jarvis loads encrypted mailbox grants from MongoDB. Do not put mailbox settings or tokens into deployment variables. |
| jarvis-onboarding | LIBRECHAT_MONGO_URL (including database). Grant read access to encrypted user_prompts and channel routes and read/write access to the Jarvis inbound queue. Allow LibreChat replica set transactions with read access to users and LiteLLM key expiry metadata and read/write access to conversations and messages. |
| jarvis-telegram-mcp, jarvis-teams-mcp, jarvis-jabber-mcp, jarvis-email-worker, jarvis-slack-worker, jarvis-mattermost-worker | For each enabled connector, provide its own `CREDENTIAL_KEY` matching the platform entry in the API Secret and a dedicated `MONGO_URL` with only `find` on `jarvis.connector_credentials`. Mattermost also needs the action database grant below. |
| jarvis-mcp | Supply read-only `MONGO_URL`, `LIBRECHAT_MONGO_URL` and `LIBRECHAT_REDIS_URL` in the MCP Secret. Limit access to [the gateway’s required records](../mcp/README.md). Match the database names and Redis prefix used by LibreChat. See [scope checks](owner-inference.md#tool-invocation-scope). |
| jarvis-librechat | MONGO_URI, REDIS_URI, CREDS_KEY, CREDS_IV, JWT_SECRET, JWT_REFRESH_SECRET, OPENID_ISSUER, OPENID_CLIENT_ID, OPENID_CLIENT_SECRET, OPENID_SESSION_SECRET, plus any unrelated provider credentials. Keep user and master keys out of the Kubernetes Secret. Jibre reads MONGO_URI and JWT_SECRET only from this Secret. Restrict identity-provider access to approved accounts. Keep signing and encryption keys identical on every replica. |

## Import storage and search

Users can search imported content or review it chronologically while their
current grants allow access. Provision the [private bucket and Secrets](../chart/STORAGE.md)
in the release namespace before starting the API, indexer and scraper.
Bundled RustFS needs a retained volume, an administrator Secret for the server
and bootstrap Job, and a separate bucket-limited IAM user Secret for the three
workloads. Their init containers wait for access to the bucket. For external
storage set `storage.externalSecret` and provision the bucket, IAM permissions
and policy-enforcing STS service at the site. Neither mode exposes S3 publicly
through Jarvis ingress.

Restrict each Elasticsearch key to the exact index `jarvis-imports-v2`.
Grant no legacy index access. The indexer creates the index, so bring it up
before accepting imports on a fresh cluster.

| Workload Secret | Index privileges |
| --- | --- |
| `jarvis-indexer` | `create_index`, `view_index_metadata`, `read`, `write`, `maintenance` |
| `jarvis-api`, `jarvis-scraper` | `view_index_metadata`, `read`, `write`, `maintenance` |

For HTTPS with a private CA, Helm mounts the configured CA and supplies
`ELASTIC_CA_CERTS` to all three clients. Keep the same organization and
encryption settings across these workloads. MongoDB retains operational
state, including grants and collector checkpoints. No MongoDB records
collection or object-reference grant is needed for new imports.

Originals use `imports-v2/<org digest>/` inside the private bucket.
`recordRetentionDays` defaults to 90 and applies to new imports only. The
indexer reconciles originals and search documents and enforces their shared
expiry. Keep bucket lifecycle expiry disabled to protect durable personal
files, task state and checkpoints. No migration or legacy cleanup is included.

## One OIDC registration

Put `OPENID_ISSUER`, `OPENID_CLIENT_ID` and `OPENID_CLIENT_SECRET` only in
`global.librechat.existingSecretName`. LibreChat loads that Secret. The Jarvis
API reads the three OIDC keys by reference. The onboarding worker receives
no OIDC settings. It uses organization and normalized email for delivery. Register both HTTPS callbacks on that client,
`/api/v1/auth/callback` at the Jarvis origin and `/oauth/openid/callback` at
the LibreChat origin. Roll out all affected pods after rotation. The Helm
deployment supplies the registration directly. Jarvis exposes no SSO settings page or configuration API.

Set `oidc.adminGroup` explicitly in every environment. It must match one
entry in the signed ID token’s `groups` array exactly. Use `groups` in UserInfo too. Missing or malformed
claims grant no administrator access. Email and onboarding templates cannot
grant administration. Helm has no default OIDC provider. Supply the site's HTTPS issuer and
client credentials in the configured Secret. Request `openid profile email groups`
and ensure the provider controls user email addresses. Local Dex is only
part of Docker Compose.

Configure the LDAPS URL, people base DN, membership filter and attributes
under `gs.ldap`. The filter must restrict results to members of `{group}`.
GS escapes the configured group ID and substitutes it directly into `{group}`.
GS lists available group names and IDs before any presets exist. Give the
bind account read access to group metadata. `LDAP_GROUP_BASE_DN` defaults
to `LDAP_BASE_DN`. Set it separately when groups and users occupy different
branches. The default `LDAP_GROUP_FILTER` includes `group`, `groupOfNames`,
`groupOfUniqueNames` and `posixGroup`. `LDAP_GROUP_NAME_ATTR` defaults to
`cn`. `LDAP_GROUP_ID_ATTR` defaults to `dn`, which uses the full entry DN.
For full DNs use `(memberOf={group})`. If the filter constructs the DN
from a common name, select `cn` as the ID attribute instead.

Administrators can enter group IDs before sync. GS searches for members
only after a group is configured. Every saved group participates in
automatic onboarding. Sign-in works independently of sync.

Set `gs.ldap.emailAttribute` to an administrator-controlled attribute such as
`mail`. Require a unique address per user across the directory. Never recycle
addresses because the normalized email identifies the user within the organization.
Set `gs.directorySecret` to the name of an existing Secret in the release
namespace containing `LDAP_BIND_DN` and `LDAP_BIND_PASSWORD`. Keep both
credentials out of values.yaml. GS requires no OIDC settings or access to
the sign-in Secret. See [LDAP identity](onboarding.md#ldap-identity).

Secret names and key selectors are in [values.yaml](../chart/values.yaml). Set `workloads.be.secret` and `global.librechat.existingSecretName` for the shared sources. Jibre reads the Chat database URI through `workloads.jibre.mongoUriKey`. Supply each platform key separately through the site secret manager. Keep the key map and global encryption key out of connector Secrets. The platform keys protect stored credentials and never travel in headers. Remove obsolete internal bearer entries from existing Secrets and restart the affected workloads. For bundled ECK, `elasticCA.bundledSecret` substitutes the cluster name unless `elasticCA.secret` overrides it. See [direct LiteLLM and Jibre setup](owner-inference.md#direct-litellm-access) before upgrading.

## Mattermost onboarding buttons

With `mattermost.enabled=true`, Helm sets `MATTERMOST_ACTION_URL` to the public Jarvis origin plus `/api/mattermost/action`. The generated ingress routes that exact path to the connector’s ClusterIP Service on TCP 8080. For a site gateway, configure the same exact match ahead of the general `/api` rule. Preserve the method and request body. The connector accepts POST only. Allow the Mattermost server to reach the public callback and the gateway to reach the connector through `network.ingressFrom`.

Keep `MONGO_URL` read-only for connector credentials. In `jarvis-mattermost-worker`, add a separate `MONGODB_URI` pointing to the same MongoDB cluster as BE with privileges scoped to `jarvis.actions`. Helm fixes `MONGODB_DATABASE` to `jarvis` so BE can remove actions during user deletion. Match `workloads.mattermost.orgId` (`ORG_ID`, default `default`) to the API organization. Allow both MongoDB destinations in `network.connectorMongoTo`.

Invitation jobs carry the base welcome in `text` and ordered skill entries in `skills`, each with `name` and `message`. The connector handles button clicks for the intended user, configuration, direct channel and onboarding post.

## Email worker

Set `email.enabled=true` to add Email to the connector catalog. Administrators configure mail servers and account credentials in Jarvis. Helm adds `email` to `CONNECTORS_ENABLED` and starts a worker whose only listener is the private personal sending endpoint. Use `workloads.email.secret` for the email key and MongoDB URI. Allow MongoDB through `network.connectorMongoTo` and [mail egress](connector-networking.md#email-worker) to the configured servers.

## Static files, Alfred downloads and device API

Users download the installer for their operating system from the frontend. To supply the files from storage, create a PVC in the release namespace that all FE replicas can mount concurrently. The volume root corresponds to the public `/static/` path. Publish only public files. Use a writable mount to copy the approved installers into `alfred/` at the volume root. Preserve relative symlinks and their versioned targets together, and grant the FE process read access.

| Platform | Path relative to volume root | Public path |
| --- | --- | --- |
| Windows | `alfred/Alfred-Setup.exe` | `/static/alfred/Alfred-Setup.exe` |
| macOS | `alfred/Alfred.dmg` | `/static/alfred/Alfred.dmg` |
| Linux | `alfred/alfred-linux` | `/static/alfred/alfred-linux` |

Set `workloads.fe.staticExistingClaim` to the claim name. FE mounts it read-only at `/srv/jarvis/static`. Leave the value empty to use files already in the FE image. The mount covers the entire static directory. Helm packages no release files. Missing files return HTTP 404.

The management Ingress routes `/static/` to FE and `/api/alfred/` to BE, including browser pairing, manual code issuance and cancellation, redemption, credential renewal, registration, devices, status, preview and ingestion. Apply the same prefix routes at a site gateway. Preserve paths, methods, authorization headers and request bodies. No separate Alfred server container is required.

### Alfred WebSocket

Alfred opens `wss://<public-jarvis-host>/api/alfred/ws` from the desktop. No inbound desktop port is needed. The management Ingress routes that exact path to `<release>-be:8001`, where the Alfred connector authenticates the device. A site-managed gateway needs the same route.

Preserve the path and `Authorization` header without logging credentials. Forward the HTTP/1.1 WebSocket handshake, including `Upgrade: websocket` and `Connection: Upgrade`, and allow the `101 Switching Protocols` response and bidirectional traffic. Set idle timeouts long enough for the client’s keepalive interval at each proxy. Use `ingress.annotations` for controller-specific settings if required. The chart assumes no particular controller.

Keep the existing BE replica count. The connector coordinates requests across replicas through encrypted, transient data on the shared MongoDB device records. No session affinity is required.

## Telegram private messages

Set `telegram.enabled=true` after creating the Secret in the release namespace. Mirror `jarvis-telegram` if using a private registry. Both BE and the connector need HTTPS access to `api.telegram.org`. BE calls `getMe` for optional account linking. Include the Bot API peers in `network.httpsTo.be` and `network.httpsTo.telegram` when restricting egress. Keep Telegram disabled if either workload lacks access. One replica with the Recreate strategy long-polls for updates. No webhook or public ingress is needed. BE uses `TELEGRAM_URL` at `http://<release>-telegram:8000`.

Add each bot separately in Jarvis Admin using only its bot token. Keep bot tokens out of Helm values. Telegram group updates are ignored.

Configure a **Default** cohort to welcome people who send a private message or plain `/start` without a domain account, email or prior sign-in. The enrollment message triggers the welcome and stays out of LibreChat. Without Default, an unmatched sender receives the walk-in error. After adding Default, wait for a new private message to trigger enrollment.

Jarvis identifies standalone users across bots by organization and verified numeric Telegram user ID. Authorization, conversations and delivery remain specific to each bot and configuration.

**Link Accounts** is optional, including for existing standalone users. In the signed-in **My Connections** page, choose **Link Accounts** for the intended bot. Open Telegram and tap **Start** in the private bot chat. Return to **My Connections** and select **Check for code**. Verify that the numeric Telegram ID matches your private bot message. Enter the eight-digit code there in Jarvis, confirm ownership and select **Confirm link**. Keep the link and code private.

Only future private messages with that bot use the signed-in account. Previous history and credentials stay separate, and an existing domain link cannot be reassigned.

## Native LibreChat skills

**Resources** shows the signed-in owner’s native LibreChat skills. Jarvis matches each catalog skill by its native name and compares content checksums. If a matching skill differs, check your personal edits before choosing **Pull** to replace the personal version. Automatic pushes add missing skills only and preserve personal edits. Other resource types keep their existing storage and behavior.

The API and onboarding worker use the owner’s access token from Jibre to call `/api/skills` through `LIBRECHAT_INTERNAL_URL`. Keep this private route available to both workloads. Native skill operations require no `SKILL_CLIENTS` entry.

### Skill onboarding for all users

In the skill’s **Allowed groups** table, choose a mode from each group’s dropdown, including **Default** (`group_id: null`).

- **Available in UI** (`pull`) lets users pull the skill from the catalog. Onboarding skips installation and leaves it out of the welcome.
- **Auto install** (`push`) silently installs a missing personal copy in LibreChat.
- **Highlight in onboarding** (`option`) automatically installs a missing personal copy before the welcome and highlights the skill in the welcome. Only this mode enables the message editor and requires a message. Switching modes preserves the text.
- **Auto use** (`always`) silently installs a missing personal copy and enables native LibreChat `alwaysApply`.

Automatic installation preserves personal edits. Clicking an onboarding button or confirming an action link submits `Onboard skill <name>` as a visible, normal LibreChat user turn using the skill name from the welcome. Typed replies go through unchanged. Neither action nor a typed reply installs a skill.

Existing selections stay unchanged. Export and import preserve each mode and message. Import keeps explicit group rules and gives an explicit **Default** row precedence. Otherwise, choose among distinct installation rules in the import draft to set the Default mode and message. **Auto use** follows the same import and priority rules as **Auto install**.

All three automatic installation modes on **Default** apply at onboarding to everyone, including directory users. Directory users still need a matching group for automatic enrollment. A Default cohort handles unmatched walk-ins only.

For each skill, the lowest numeric priority wins among matching directory groups with a configured cohort and the applicable Default row. Default installation rules use the Default cohort’s priority or rank last if no such cohort exists. A winning **Available in UI** row suppresses lower-priority installations and highlights. Highlighted messages appear in priority order. Equal priorities have no tie-breaker.

Users retain access to skills highlighted for them. A Default **Available in UI** row alone does not give everyone access. Default grants no LDAP membership, unrelated group skills, agents or templates. Changing a rule leaves installed LibreChat skills intact.

## Scheduled Chats

For category-based sending, allow BE to reach the LiteLLM chat completions endpoint. The classifier uses the owner’s personal key and requires JSON output. An unavailable classifier blocks a category-based send. Channel and connection rules take precedence.

Put the preferred LiteLLM model alias first in `ownerLLM.models`. Helm sets `LIBRECHAT_ENDPOINT=LiteLLM` and `LIBRECHAT_MODEL` to that first alias on both the BE API and onboarding worker. The Jarvis MCP tool `agent_create` uses the same defaults as onboarding and new channels.

Users can create recurring prompts for saved agents in LibreChat. Each run starts a fresh conversation. Helm enables this experimental feature and lets users create schedules through `chatConfig.interface.schedules.use` and `create`, both supported by the [v0.8.9 schema](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/packages/data-provider/src/config.ts#L3460-L3465). To disable scheduling site-wide, set `chatConfig.interface.schedules: false`.

Restart LibreChat replicas after applying the configuration. If existing users cannot create schedules, check their effective **SCHEDULES** permissions for use and creation in the LibreChat Admin Panel. The startup settings seed the built-in user role.

Use the standard LibreChat server entrypoint, shared MongoDB and persistent Redis Streams. The chart already enables `USE_REDIS` and `USE_REDIS_STREAMS`. Supply `REDIS_URI` in the Chat Secret and allow Redis egress. Keep a shared durable checkpointer such as the default MongoDB checkpointer for agents that can pause for input or tool approval. Leave `SCHEDULES_DISABLED` and `SCHEDULES_SINGLE_PROCESS` unset for this multi-replica deployment.

Scheduled runs use the owner's model access. Tools requiring interactive login can prevent a run from starting. Enabling schedules grants no unattended MCP permissions. Review [LibreChat scheduling prerequisites and consent](https://www.librechat.ai/docs/configuration/scheduled_chats) before enabling unattended tool access.

## Private personal sending

Helm sets `PERSONAL_SEND_URLS` on BE to a JSON object mapping each enabled platform to `http://<release>-<platform>:8091`. With no connectors enabled the map is empty. BE calls `POST /send` with only `user_id`, `config_id`, `channel`, `text`, `as` and `at`. Internal calls carry no service bearer. Service chats use the bound service session. For credential-backed sends the connector posts all fields except text to `/api/v1/workers/{platform}/personal`. BE checks the current owner, account binding, configuration and permission and returns only a credential ID. The connector reads the encrypted MongoDB record, checks its 60-second expiry, decrypts it with its platform key and verifies the same IDs, channel and explicit send permission. Unsupported personal sending returns HTTP 501. Never substitute a service account or retry an uncertain send.

Keep TCP 8091 on ClusterIP only and off public gateways. The connector ingress rules admit only same-release BE pods in the release namespace on that port. Use a network plugin that enforces NetworkPolicy and avoid overlapping policies that grant broader ingress. If replacing BE egress rules, allow DNS and TCP 8091 to enabled connector pods. Protect internal HTTP traffic and exclude authorization headers and request bodies from logs.

## Internal HTTP origins

Ingress terminates public HTTPS. Helm sets connector `JARVIS_URL` directly to `http://<release>-be:8000` and rejects connector environment overrides. The gateway targets only `<release>-be:8001` for the public API, including health and authenticated external ingestion. The BE Service stays ClusterIP. With either setting of `network.enabled`, the chart limits private listener ingress to the same release and namespace. Kubernetes combines grants from all matching policies, so remove any site rule that opens these ports to other pods. Keep `publicUrl` and LibreChat’s browser origins on HTTPS for links, sign-in and Secure cookies. Configured HTTPS endpoints verify certificates. HTTP exposes credentials and content to network observers.

| Caller | Default private destination |
| --- | --- |
| Enabled connectors | BE port 8000 via `JARVIS_URL` for `/api/v1/internal/*` and `/api/v1/workers/*` only |
| LibreChat | `POST http://<release>-mcp:8000/api/mcp` with a personal bearer |
| MCP gateway | `POST http://<release>-be:8002/internal/tools` with the same personal bearer |
| API and onboarding | Jibre on port 8000 |
| API and onboarding | Stock LibreChat Service via `LIBRECHAT_INTERNAL_URL` for native key, skill and chat requests |
| API | Private Jabber, Teams and Telegram HTTP Services on port 8000 when enabled |
| API, indexer and scraper | Elasticsearch on `network.ports.elastic` and bundled RustFS on TCP 9000, or the configured external S3 and STS origins |
| RustFS bootstrap Job | Bundled RustFS on TCP 9000 |

### Personal MCP authentication

Mirror the `jarvis-mcp` image pinned in [the MCP subchart](../chart/charts/mcp/values.yaml). Set `workloads.mcp.orgId` to the same organization as BE (default `default`). The gateway gets the same `LIBRECHAT_URL` as BE for Origin checks and its own `JARVIS_URL` pointing to BE port 8002. Its private readiness path is `GET /health`.

Onboarding provisions the owner's `JARVIS_USER_KEY` through LibreChat. The chart configures the single `jarvis` server with `startup: false`, `serverInstructions: true` and the personal `Authorization: Bearer {{JARVIS_USER_KEY}}` placeholder. Keep individual credentials out of Helm, shared Secrets and logs. Jarvis stores only a digest alongside the owner, organization and active status. The gateway ignores caller identity headers. BE independently verifies the credential, enrollment, ownership and permissions on each tool operation.

Allow only LibreChat to reach the gateway and only the gateway to reach BE port 8002. Keep both off public ingress. Configure `network.mcpMongoTo` with MongoDB peers. When replacing egress rules, preserve DNS, the two private HTTP routes above and gateway access to MongoDB. Upgrade the gateway, BE, onboarding and LibreChat configuration together. Restart LibreChat after updating the mounted configuration.

### Service-account delivery

Helm supplies bare `JABBER_URL`, `TEAMS_URL` and `TELEGRAM_URL` origins to BE for enabled platforms. BE posts JSON directly to `/message` or `/onboarding` with one `X-Jarvis-Config-Id` header. A successful submission does not guarantee delivery. Do not replay an unconfirmed send. Personal sending stays on the separate port 8091.

For configurable destinations, set the transport directly in the URL. LibreChat’s MCP domain restrictions and Kubernetes network policies still apply. If replacing generated network policies, preserve these caller-to-pod routes, DNS and the configured ingress peers. Keep Jibre off ingress. Only Jibre and LibreChat receive the access-token signing secret.

Use workloads.NAME.env only for nonsecret strings such as OTEL_EXPORTER_OTLP_ENDPOINT. The chart supplies PUBLIC_URL and the relevant LIBRECHAT_URL. Only the API, indexer and scraper receive ELASTIC_URL. Allow DNS and both external storage origins for those three clients when using external storage. Set workloads.NAME.additionalEgress to Kubernetes egress rules for site-specific ports, including OTLP or custom MCP ports. Standard egress rules allow DNS and additional destinations by workload role. Apply a site egress gateway or destination policies for domain-level restrictions. Protect external databases and ECK with site firewall or operator policies. Jarvis service accounts have no API role or mounted token.

After authorization install the transferred archive with `helm upgrade --install "$RELEASE" "$ARCHIVE" --namespace "$SITE_NAMESPACE" -f site.yaml`. Precreate Secrets, claims and any existing service accounts in that same namespace. Per-workload options include serviceAccountName, serviceType, servicePort, serviceAnnotations and ingressFrom. A disconnected site must provide reachable internal equivalents for any selected external integration. Leave unreachable connectors unconfigured.

[Back to the deployment overview](../README.md#deployment)

## Upgrading an existing installation

For an existing installation, drain outstanding delivery work and reconcile unique data before removing superseded connector Secrets and retained volumes. Replace the previous patched LibreChat image with the approved standard image after cutover. This chart does not delete existing external resources or user history.

## Microsoft Graph mail

1. Register the Jarvis public origin followed by `/api/v1/graph/callback` as a web redirect URI in the Microsoft Entra application. Use the [authorization code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow).
2. Allow the API and scraper to reach `login.microsoftonline.com` and `graph.microsoft.com` over HTTPS. Set the sync interval on each Graph connector in Jarvis. Keep the scraper running for recurring [Inbox synchronization](https://learn.microsoft.com/en-us/graph/api/message-delta?view=graph-rest-1.0).
3. In **Connectors → Add connector → Microsoft Graph**, enter the application details and authorize the dedicated Jarvis account. Grant delegated `User.Read`, `Mail.Read`, `offline_access` and `Mail.Send` for the service account. Keep application credentials in Jarvis. Exclude OAuth callback query strings from access logs. Repeat for each service configuration.
4. In **My Connections**, users choose the configured organization and authorize their own Microsoft account. Inbox access and [sending mail](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-1.0) are separate permissions. Personal sending is off by default.
