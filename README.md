# Jarvis

The application connects organization-managed data sources and messaging services to Chat. See the [server plan](JARVIS-SERVER-PLAN.md) for the architecture.

[Install Jarvis on Kubernetes](#install-jarvis-on-premises) · [Rebrand Jarvis to Donna](#rebrand-jarvis-to-donna) · [Run locally on macOS](local/README.md)

The local environment includes [LiteLLM setup and account instructions](local/README.md#local-litellm).

For a concrete guide to how a message, mailbox page or desktop file reaches Jarvis, see [Connector workflows](docs/connector-workflows.md). The guide distinguishes the skills you can edit in Chat from the Python workflows shipped with Jarvis and Alfred.

## Personal history

Ask Jarvis about a topic or review what arrived since a specific time. The [Conversations skill](skills/jarvis-conversations.json) uses the same private search tool for both. Imported originals in RustFS and their Elasticsearch entries share one retention window, 90 days by default. Revoking a source removes access through that connection. [Personal files](skills/jarvis-storage.json) and the [Morning Brief task list](skills/task-management.json) have a separate lifetime.

## Calendar

Open **Calendar** to browse your private schedule. Select an event to see its organizer, invitees and their responses, importance, privacy, recurrence and other event details. The tab is read-only. Each occurrence is a separate stored event. Changes affect only the selected item. Manage events through Jarvis MCP using the [Calendar skill](skills/jarvis-calendar.json). Calendar data stays in Jarvis MongoDB, outside general search.

## Resource library

In **Overview → Skills**, administrators can export a skill as JSON or select several skill files in one import. Review the allowed groups and onboarding modes before saving. Each file creates a separate skill, even if the name already exists.

Open **Resources** to compare [available skills](docs/resource-library.md) with your native LibreChat skills. Add a missing skill or pull a changed version after reviewing your own edits. Agents and prompt templates remain personal Jarvis copies. The application checks access again whenever you browse, open or pull a shared item.

## Restrictions

Save category, connection and channel rules independently for **Send as Me** and **Send as 🧞**. Select trusted private chats only for rules that should apply exclusively there. On the first verified private onboarding reply, [Onboarding](skills/jarvis-onboarding.json) calls `restrictions_initialize` to create an editable **clear intent** category only if the owner has no saved settings. Jarvis checks these rules for each `send_message` call. Only Allow proceeds to a destination history check. Ask sends the proposal privately to your verified primary chat for approval. The proposed message stays unsent. If you are already in that chat, Jarvis returns the decision there. Without a reachable primary, the request is dropped. An unmatched request is blocked. See [Intent Classification](skills/jarvis-intent-classification.json) and [Sending Messages](skills/jarvis-sending-messages.json).

## Connector polling

In **Overview → Connectors**, enter the required intervals in whole seconds for each account. Jarvis rejects missing or invalid timing settings.

| Connector | Service polling (seconds) | Inbox or personal sync (seconds) |
| --- | --- | --- |
| Slack and Mattermost | 1–120 | 1–86,400 |
| Teams | 1–120 | — |
| Telegram | 1–20 long poll timeout | — |
| Cisco Jabber | 1–120 directory refresh | — |
| Email | 1–120 | 1–86,400 for IMAP |
| Microsoft Graph | — | 1–86,400 for service and personal Inboxes |

Telegram returns updates as they arrive and Jabber receives XMPP messages continuously. A sync interval is the delay after a successful pass. Worker availability and provider rate limits can extend the delay. Delivery queues, retries and connection heartbeats run independently.

### Mail and Slack connections

In **Connectors → Add connector → Microsoft Graph**, configure the Microsoft application and authorize the Jarvis service mailbox. Each user can then select the organization in **My Connections** and authorize their own Inbox separately. Personal sending requires **Allow send**. See [Microsoft Graph setup](docs/helm-deployment.md#microsoft-graph-mail). Choose one import path per mailbox across Graph, IMAP and Alfred Outlook.

In **My Connections → Slack**, choose a configured service for the workspace and supply your Slack user ID, channels and personal OAuth token. Your service selection determines the sync interval. The selected service configuration ID is required even when only one service exists in the workspace. Disconnect to stop polling.

### Onboarding skills

In **Overview → Skills**, import [Assistant overview](skills/jarvis.json) with **Auto use** and [Conversations](skills/jarvis-conversations.json) with **Auto install**. The overview directs LibreChat to the conversation skill on each turn. MCP initialization only points to installed skills.

Import [Alfred](skills/alfred.json), [Mattermost](skills/mattermost.json), [Outlook](skills/outlook.json) or [Email](skills/email.json) in **Overview → Skills**. Each file defaults to **Highlight in onboarding**. Jarvis installs each selected skill before sending the welcome. Choosing a highlight starts a private LibreChat turn. Review the Default audience and group overrides before saving. The links use your public Jarvis address. A skill opens setup and grants no mailbox or channel access by itself.

The [Alfred skill](skills/alfred.json) links to Windows, macOS and Linux downloads served by FE under `/static/alfred/`. Pair through browser confirmation or a [single-use manual code](docs/onboarding.md#pair-alfred). Alfred renews device credentials automatically. See [publishing the installers](docs/onboarding.md#publish-alfred-installers). Outlook uses the local collector. In **My Connections**, configure each [email connector](connector/email/) separately. **Allow send** starts off. Enable it to send from your own mailbox with the IMAP password or a separate SMTP password. Only administrators select servers and ports. Choose a single import path for each mailbox.

## Messaging

Connector source lives under [connector/](connector/). The [Alfred desktop client](alfred/) includes a local Outlook collector. The [Alfred server connector](connector/alfred/) handles device pairing and revocation through the Jarvis API. See the [desktop requirements](MURMUR-CLIENT-PLAN.md#alfred-requirements).

[Local Compose](local/README.md) starts Slack, Cisco Jabber, Mattermost, Teams and Telegram connectors by default. In **Overview → Connectors**, enter the account and connection settings for each platform you want to use. Starting a connector alone does not connect it to a platform.

For [Slack](connector/slack/README.md), enable Socket Mode and interactivity in the Slack app. Every Slack connection requires both a bot token and an app-level token with `connections:write`. See [onboarding actions](docs/onboarding.md#choose-a-skill-from-a-welcome) for how each platform handles selections.

For [Telegram](connector/telegram/README.md), add a bot in **Overview → Connectors**. With a **Default** cohort configured, anyone who sends the bot a private text or presses **Start** can onboard using their Telegram ID. Under **Overview → Skills**, add **Default** and choose **Highlight in onboarding** to install the skill and include its message in the welcome. Users who want to connect a domain account can use **My Connections → Link Accounts**.

Invite the assistant to a supported group chat to route messages to each eligible member’s own Chat conversation. Members manage their chats independently in Settings. New groups start active unless the member chooses opt-in. Changing this preference leaves previously discovered chats unchanged.

Administrators can search the [Overview user table](docs/onboarding.md#overview-and-repeat-onboarding) and repeat onboarding for one or more users. Both automatic and repeat onboarding use each configured service account with a verified recipient. Personal history imports require their own authorization and credentials. Inviting the assistant grants no access to personal history.

## Local development

For development on macOS, follow the [local Docker Desktop guide](local/README.md) and the
[OIDC login and local LDAP accounts](local/README.md#try-automatic-onboarding-with-local-ldap).

## Install Jarvis on premises

This walkthrough installs **Jarvis** at `https://jarvis.example.org`, with
Chat at `/chat/`. A site-owned Helm parent chart supplies environment values
and references the packaged Jarvis chart as an OCI dependency. The example
uses release `jarvis` in namespace `jarvis-site`. Replace the example hosts,
storage classes, selectors and registry paths with your own.

**Chart 0.1.2** adds bundled ECK, static icon mounts and the shared Chat
title. It keeps all eleven service images at `0.1.1` for `linux/amd64`.
That frontend build predates the single-name change. Its management tabs
can still show **Management** as the suffix. The navbar and Chat use the
configured name. A frontend build with the single-name change is needed
for matching management tab titles.

### 1. Prepare the cluster and registry

- Provision Kubernetes 1.25 or later, Linux AMD64 nodes, a dedicated namespace,
  a NetworkPolicy-capable network plugin, an HTTPS ingress controller, DNS and
  TLS. Provide a metrics server for the default Chat autoscaler.
- Choose a storage class for Elasticsearch and RustFS and shared ReadWriteMany
  storage for Chat. Review [ECK cluster permissions](#bundled-elasticsearch)
  with the cluster administrator before the first sync.
- Make the [pinned images](docs/offline-packaging.md) available to the cluster.
  Mirror the Jarvis services, RustFS and its bootstrap client, LibreChat, ECK
  and Elasticsearch, plus any optional services you enable. Configure image
  pull Secrets in the release namespace. Keep the chart repository separate
  from image prefixes.
- If the parent creates Percona MongoDB or Vault resources, install the
  corresponding operators and CRDs first. Allow those resource kinds and
  any parent-managed PersistentVolumes in the Argo CD project.

### 2. Create the site parent chart

In your site repository create `charts/jarvis-site/Chart.yaml`. Use the
Docker Hub repository below or your own mirror. The repository URL ends
at the directory containing the chart.

```yaml
apiVersion: v2
name: jarvis-site
version: 1.0.0
dependencies:
  - name: jarvis
    version: "0.1.2"
    repository: oci://registry-1.docker.io/guydo
```

On a connected machine, authenticate using the site's approved credentials.
Resolve the dependency once, review and retain `Chart.lock`, then use
`helm dependency build charts/jarvis-site` for subsequent locked builds.

```sh
helm registry login registry-1.docker.io
helm dependency update charts/jarvis-site
```

For Argo CD, register the Helm repository with the repo-server before it
renders the parent. Set `type: helm`, `enableOCI: "true"` and
`url: registry-1.docker.io/guydo` without the scheme. Grant read
access to the chart and allow the repository in the AppProject. Workload
pull Secrets and application Vault records cannot authenticate repo-server.
For disconnected installations, transfer the assembled parent archive with
its dependencies and mirror the images separately.

### 3. Set the site and environment values

Put shared settings in `charts/jarvis-site/values.yaml`. Keep environment
overrides in `values.staging.yaml` and `values.production.yaml` beside it.
The example below uses bundled search and a site-provided MongoDB and Redis.
The [alternative site example](chart/site.example.yaml) uses external search
and a separate gateway. For a direct Jarvis install, omit the outer `jarvis:`.

```yaml
jarvis:
  branding:
    name: Jarvis
  global:
    imagePrefix: images.example.org/apps/
    librechat:
      existingSecretName: jarvis-librechat
  imagePullSecrets: [{name: registry-pull}]
  publicUrl: https://jarvis.example.org
  ingress:
    enabled: true
    host: jarvis.example.org
    tlsSecret: jarvis-tls
  oidc:
    adminGroup: jarvis-admins
  ownerLLM:
    baseURL: https://models.example.org/v1
    models: [gpt-4o-mini]
  librechat:
    imagePullSecrets: [{name: registry-pull}]
    librechat:
      configEnv:
        DOMAIN_CLIENT: https://jarvis.example.org/chat
        DOMAIN_SERVER: https://jarvis.example.org/chat
  network:
    ingressFrom:
      - namespaceSelector:
          matchLabels: {kubernetes.io/metadata.name: ingress-system}
        podSelector:
          matchLabels: {app: gateway}
    mcpMongoTo:
      - podSelector:
          matchLabels: {app: mongodb}
    mcpRedisTo:
      - podSelector:
          matchLabels: {app: chat-redis}
  elastic:
    enabled: true
  eck-operator:
    installCRDs: true
    managedNamespaces: [jarvis-site]
    webhook:
      enabled: true
      namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: jarvis-site
```

Use the actual ingress class if the cluster has no default. Match the
network selectors to the controller and database pods. Same-namespace
selectors above assume both databases run in `jarvis-site`. Check
[gateway routes and egress](docs/connector-networking.md), including the
Alfred WebSocket upgrade at `/api/alfred/ws`. Keep the internal APIs private.
Choose model aliases served by your LiteLLM endpoint. The first is the default.
For private CAs configure `jarvis.trust.be` and adapt the
[LibreChat CA mounts](chart/librechat-ca.yaml). Keep private keys out of CA bundles.

### 4. Prepare databases and persistent storage

Provide a transaction-capable MongoDB replica set or sharded cluster, for
example through Percona. Use separate `jarvis` and `LibreChat` databases,
TLS and dedicated principals. Provide persistent Redis with Streams for Chat.
The chart disables LibreChat's bundled MongoDB and Redis by default.
Give MCP a separate read-only MongoDB identity and a restricted Redis reader
for the same database and key prefix as Chat. See [MCP grants](mcp/README.md).

| Storage | What to prepare |
| --- | --- |
| Chat uploads | Create RWX claim `jarvis-chat-uploads` for `/app/uploads`. |
| Chat images | Provide an RWX provisioner for the default 10 GiB image claim at `/app/client/public/images`. If supplying your own claim, disable `jarvis.librechat.librechat.imageVolume.enabled` and keep both uploads and image mounts in the replacement lists. |
| Frontend files | Optionally prepare a read-only [static claim](#static-icons-and-downloads) for icons and Alfred downloads. |
| Private files | Reserve retained storage for [RustFS](chart/STORAGE.md) or configure a private external bucket and STS service. |
| Search | Reserve a volume for each [Elasticsearch node](#bundled-elasticsearch). |
| Interpreter | Leave execution disabled or [prepare the packages volume](#optional-librechat-code-execution) before enabling NsJail. |

For static NFS volumes, specify each environment's full export path and PV
name explicitly. Use separate directories, a Retain policy and matching PV
`claimRef` and PVC `volumeName`. Create the directories before syncing.
Give Chat UID 1000, group 2000 write access to its two directories. Ensure
the frontend can read its public files. Confirm the nodes can mount the exports.

### 5. Register sign-in and provision Secrets

Register [one confidential OIDC client](docs/helm-deployment.md#one-oidc-registration)
for Jarvis and LibreChat using authorization code flow with PKCE and scopes
`openid profile email groups`. The signed groups array should include the
exact configured admin group for administrators. Register both callbacks.

- `https://jarvis.example.org/api/v1/auth/callback`
- `https://jarvis.example.org/chat/oauth/openid/callback`

Create the [required Secrets](docs/helm-deployment.md#site-configuration)
in the release namespace. Keep values out of Git and Helm release metadata.
If using Vault Secrets Operator, configure Vault authentication and access
per environment, map each KV record to its destination Secret and wait for
reconciliation. An earlier sync wave alone does not establish readiness.

| Secret | Purpose |
| --- | --- |
| `jarvis-tls` | TLS certificate and key for the ingress hostname |
| `jarvis-librechat` | OIDC registration, MongoDB and Redis URIs, stable Chat signing, session and encryption secrets |
| `jarvis-api`, `jarvis-indexer`, `jarvis-scraper` | Separate MongoDB grants and search keys, shared Fernet key. Configure model access, producer grants and connector keys on the API. |
| `jarvis-onboarding` | MongoDB access to both databases and the same Fernet key, without OIDC settings |
| `jarvis-mcp` | Restricted database URIs and matching Redis prefix |
| `jarvis-rustfs-root`, `jarvis-rustfs-api` | Separate bootstrap and bucket-scoped identities for bundled storage |

Use independent credentials per environment and keep organization IDs aligned.
With no producers or connectors, use `[]` for `PRODUCERS` and `{}` for
`CONNECTOR_CREDENTIAL_KEYS`. Provide additional Secrets for any enabled
connectors, directory sync or interpreter. Obtain service credentials from
their issuers. Keep the generated S3 connection Secret chart-owned.

### 6. Install and complete first startup

For a fresh bundled search cluster, create a temporary
`charts/jarvis-site/bootstrap.yaml` to hold search consumers until their
API keys exist. Keep ECK, its CRDs and Elasticsearch in the same sync.

```yaml
jarvis:
  workloads:
    be: {replicas: 0}
    indexer: {replicas: 0}
    scraper: {replicas: 0}
```

Choose one deployment owner for the release.

- **Argo CD** — Point the Application at `charts/jarvis-site`, choose the
  destination cluster and namespace, set release name `jarvis`, and load
  the environment values followed by `bootstrap.yaml`. Sync the application.
- **Helm** — With the target namespace prepared and dependencies available,
  run the following from the site repository. Create the environment file
  first, using `{}` if all values are already in the shared file.

```sh
helm upgrade --install jarvis charts/jarvis-site --reset-values \
  --namespace jarvis-site \
  -f charts/jarvis-site/values.staging.yaml \
  -f charts/jarvis-site/bootstrap.yaml
```

When Elasticsearch is ready, issue [three scoped API keys](docs/helm-deployment.md#import-storage-and-search)
for `jarvis-imports-v2`. Store each encoded key as `ELASTIC_API_KEY` in its
workload Secret. Grant index creation only to the indexer. Start the indexer
first by changing its bootstrap replica count to one and syncing again.
Once it creates the index, remove the bootstrap file from the values list
and sync again, or repeat the Helm command without the final `-f` option.
For existing search with the index and keys prepared, skip the bootstrap overlay.

Confirm the PVCs are bound and the databases, storage, operator and workloads
are ready. Open the site, sign in as an administrator, check **Overview**,
then open `https://jarvis.example.org/chat/` and confirm its title and available models. Configure
service accounts in the admin UI and [import the onboarding skills](#onboarding-skills).
Promote the reviewed chart lock and environment-specific settings together.

Back up MongoDB, RustFS, Chat files and their encryption keys together.
After rotating a Secret, restart workloads that consume it through environment
variables. For RustFS user rotation, also reconcile the bootstrap Job.

### Optional LibreChat code execution

Helm defaults to `codeExecution.mode: disabled`. The [local Compose launcher](local/README.md) defaults to NsJail on Mac. Set `JARVIS_CODE_EXECUTION_MODE=disabled` to run locally without an interpreter. Ordinary Jarvis MCP calls remain available in either case.

**For NsJail, populate the runtime volume manually before installation.** Prepare a package tree matching the runner version and CPU architecture on a connected machine. Transfer the complete tree to the site and copy its contents into the root of the existing packages volume. The runner mounts it read-only at `/pkgs`. Check that `/pkgs/python`, `/pkgs/node`, `/pkgs/bun` and `/pkgs/bash` are present, with executable permissions and symlinks intact. Avoid an extra `/pkgs/pkgs` directory.

For Helm, follow the [interpreter setup guide](chart/CODE-EXECUTION.md) for credentials, runner permissions and storage. In the site parent, replace the example claim and Secret with the names in the release namespace.

```yaml
jarvis:
  codeExecution:
    mode: nsjail
    existingSecret: jarvis-code
    packagesClaim: interpreter-packages
```

The [upstream initializer](https://github.com/LibreChat-AI/code-interpreter/blob/v1.29.6/docker/package-init.sh) downloads runtime dependencies, so keep it off at the offline site. Each installation supplies its own images through Helm overrides. Jarvis CI neither mirrors interpreter images nor produces a runtime archive. MicroVM mode requires KVM-capable nodes and a runner with the packages baked in.

## Application configuration

- [Cohorts and personal mining](docs/onboarding.md)
- [Personal prompts and owner inference](docs/owner-inference.md)
- [Direct messages, invited groups and chat settings](docs/channel-routing.md)
- [Microsoft Teams work account setup](connector/teams/README.md)
- [Separate Mattermost conversations](docs/mattermost.md)
- [Alfred imports and two-way Jabber chats](docs/jabber.md)

## Site branding

A user sees the configured name in the navigation bar and a page title such as
**My connections | Jarvis**. Inside the workspace, labels such as **Primary connection**,
**Personal credential** and **Open workspace** stay the same across sites.
Alfred keeps its own name. The site name and tab suffix both default to
**Assistant**. The initial management HTML uses a neutral title
and `/branding/favicon.svg` before the app reads its public configuration.

The installation above sets `jarvis.branding.name: Jarvis`. For a direct
chart installation use `branding.name: Jarvis`.

### Rebrand Jarvis to Donna

Change only the display name in the site parent's environment file.
Keep the release, namespace, database names, volume claims and URLs unchanged.

```yaml
jarvis:
  branding:
    name: Donna
```

Apply the overlay through the same deployment owner and restart Chat.
The navbar now reads **Donna** and Chat shows **Chat | Donna**. The
single-name frontend shows **My connections | Donna**. See the
[0.1.2 frontend limitation](#install-jarvis-on-premises).
For local Compose use `{"name":"Donna"}` in `site.json`.

Use a nonblank, single-line name. Remove the separate `branding.title` setting
when upgrading. Helm generates `/branding/site.json` for the
frontend and sets `SITE_NAME` from `branding.name` for backend messages.
The frontend reads JSON at runtime. No Vite rebuild is needed to rename a site.
Generated welcomes, linking codes, service email subjects and Slack setup
use the configured identity. The Chat web app manifest uses the site name
and favicon. The namespace-local `jarvis-chat-branding` ConfigMap supplies
`Chat | <name>` through the `APP_TITLE` reference in `global.librechat.env`.
Keep that entry when overriding the list. Remove any separate
`librechat.librechat.configEnv.APP_TITLE` and use
`librechat.librechat.configEnv.CUSTOM_FOOTER` for the footer (default `Chat`).
Restart Chat pods after changing startup settings. LibreChat retains
its own initial HTML and may show its product name before startup.

### Static icons and downloads

To use external SVGs, include the static claim and enable `staticIcons`
in the parent values. Replace the artwork independently of the display name.

```yaml
jarvis:
  branding:
    name: Jarvis
    staticIcons: true
  workloads:
    fe:
      staticExistingClaim: fe-static
```

Populate the claim before starting the frontend. Only put public files on it.

| Path from the claim root | Read-only frontend mount | Browser URL |
| --- | --- | --- |
| Entire claim | `/srv/jarvis/static` | `/static/` |
| `branding/logo.svg` | `/srv/jarvis/branding/logo.svg` | `/branding/logo.svg` |
| `branding/favicon.svg` | `/srv/jarvis/branding/favicon.svg` | `/branding/favicon.svg` |

Use trusted SVGs. Remove manual mounts at those paths and inline
`branding.logo` or `branding.favicon` settings. With `staticIcons: false`
(the default), the frontend uses its bundled icons. Keep the [Alfred downloads](docs/onboarding.md#publish-alfred-installers)
in `alfred/` on the same claim. Restart frontend pods after replacing subPath files.

For local Compose, put `site.json` (for example `{"name":"Jarvis"}`),
`logo.svg` and `favicon.svg` in one public directory. Run
`SITE_BRANDING_DIR=/absolute/path/to/branding ./local/start.sh` after changes.
The launcher reads the same JSON for backend identity, Chat title and manifest.
Omit the directory to use the bundled files.

Bundled [skills](docs/resource-library.md) separate a visible title such as
**Calendar** from its LibreChat identifier `jarvis-calendar`. Review updates to
existing catalog entries and personal copies separately. Site configuration leaves
authored welcome text, saved names, schedules and credentials unchanged.
The MCP server ID stays `jarvis` and its credential key stays `JARVIS_USER_KEY`.

## Bundled Elasticsearch

The source chart uses `elastic.enabled: true` to include one
`eck-elasticsearch` 0.17.0 release dependency (alias `elastic`) and
`eck-operator` 3.2.0 with its packaged `eck-operator-crds` dependency.
Both charts come from `https://helm.elastic.co`. Keep the CRDs, operator
and Elasticsearch resource in the same Argo CD sync so initial discovery can
resolve `elasticsearch.k8s.elastic.co/v1`. Do not add parallel dependencies
for the same cluster or a second Elasticsearch resource.

Set **both** namespace fields to the Helm release namespace. Upstream reads
them literally. The chart rejects empty or broader scopes. This example is
for the same parent chart installing Jarvis in `jarvis-site`.

```yaml
jarvis:
  eck-operator:
    installCRDs: true
    managedNamespaces: [jarvis-site]
    webhook:
      enabled: true
      namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: jarvis-site
    image:
      repository: docker.elastic.co/eck/eck-operator
      tag: "3.2.0"
  elastic:
    enabled: true
    fullnameOverride: jarvis-search
    version: "9.2.0"
    image: docker.elastic.co/elasticsearch/elasticsearch:9.2.0
    nodeSets:
      - name: default
        count: 3
        config:
          node.store.allow_mmap: false
        volumeClaimTemplates:
          - metadata: {name: elasticsearch-data}
            spec:
              storageClassName: gold
              accessModes: [ReadWriteOnce]
              resources:
                requests:
                  storage: 20Gi
```

The example gives BE, indexer and scraper
`http://jarvis-search-es-http.jarvis-site.svc:9200`. Keep existing node set names, claim sizes and storage
classes when configuring an existing cluster. Helm replaces lists in full.
Use the site's mirrored operator repository and tag and a full tagged
`elastic.image` for Elasticsearch. These are independent of `global.imagePrefix`.
Keep the [per-workload API keys and TLS settings](docs/helm-deployment.md#import-storage-and-search).
For externally managed search, set `elastic.enabled: false` and supply
`externalElasticUrl`. That disables both bundled chart dependencies.

Assign one owner for the cluster-wide ECK API and RBAC. Before installation,
coordinate any existing operator and CRD ownership with the cluster administrator.
Do not prune shared CRDs during a handoff. Namespace filters limit watches and
admission, while cluster permissions remain cluster-wide. Allow the destination
namespace and namespaced workloads, Services, Secrets, service accounts and
Elasticsearch custom resource in the Argo CD AppProject. Its
`clusterResourceWhitelist` and the controller's Kubernetes permissions need
the following resources for initial installation and reconciliation.

| API group | Kinds |
| --- | --- |
| `apiextensions.k8s.io` | `CustomResourceDefinition` |
| `rbac.authorization.k8s.io` | `ClusterRole`, `ClusterRoleBinding` |
| `admissionregistration.k8s.io` | `ValidatingWebhookConfiguration` |

## Release destinations

[CI](ci/release.sh) builds all eleven service images for `linux/amd64`,
including on Apple Silicon. Use a builder with native or emulated amd64
support. CI resolves Helm dependencies before packaging. For a private
release set `CHART_OCI=oci://registry.example.org/team/charts`,
`DOCKERHUB_NAMESPACE=''` and an independent `IMAGE_PREFIX` such as
`images.example.org/team/`. Push charts to a writable Helm repository.
A parent dependency uses the same chart repository without the name or tag,
with `name: jarvis` and a separately pinned version.

Pull the packaged chart for a direct installation or offline transfer.

```sh
helm pull oci://registry-1.docker.io/guydo/jarvis --version 0.1.2
```

Deploy BE, Jibre, the [MCP service](mcp/README.md), LibreChat configuration and the matching connector images together. Onboarding configures the user's personal credential automatically. The single `jarvis` server at `/api/mcp` uses it for web chats and connector turns.
Re-enter personal keys under LiteLLM if they were saved under the older name.
