# Jarvis

The application connects organization-managed data sources and messaging services to Chat. See the [server plan](JARVIS-SERVER-PLAN.md) for the architecture.

The local environment includes [LiteLLM setup and account instructions](local/README.md#local-litellm).

## Resource library

Browse [skills, agents and prompt templates](docs/resource-library.md) shared with your current OIDC groups. Pull an item to save a personal copy. Later edits to the shared item leave that copy unchanged. The application checks access again whenever you browse, open or pull a shared item.

## Messaging

[Local Compose](local/README.md) starts Slack, Cisco Jabber, Mattermost and Teams connectors by default. In **Overview → Connectors**, enter the account and connection settings for each platform you want to use. Starting a connector alone does not connect it to a platform.

Invite the assistant to a supported group chat to route messages to each eligible member’s own Chat conversation. Members manage their chats independently in Settings. New groups start active unless the member chooses opt-in. Changing this preference leaves previously discovered chats unchanged.

Administrators can search the [Overview user table](docs/onboarding.md#overview-and-repeat-onboarding) and repeat onboarding for one or more users. Both automatic and repeat onboarding use each configured service account with a verified recipient. Personal history imports require their own authorization and credentials. Inviting the assistant grants no access to personal history.

## Deployment

For development on macOS, follow the [local Docker Desktop guide](local/README.md) and the
[OIDC login and local LDAP accounts](local/README.md#try-automatic-onboarding-with-local-ldap).

For Kubernetes, start with the [Helm chart](chart/Chart.yaml), [default values](chart/values.yaml) and [site example](chart/site.example.yaml).

Use one release per dedicated namespace. All Jarvis resources and bundled dependencies follow the Helm release namespace. Select it with `--namespace` so that parent and upstream charts agree. The chart creates no namespace or ingress controller. Supply a NetworkPolicy-capable network plugin, a metrics server if autoscaling is enabled, and shared ReadWriteMany storage for multi-replica Chat.

- [Offline packaging and image pins](docs/offline-packaging.md)
- [Site configuration](docs/helm-deployment.md)
- [Connector gateway and egress](docs/connector-networking.md)

## Application configuration

- [Cohorts and personal mining](docs/onboarding.md)
- [Personal prompts and owner inference](docs/owner-inference.md)
- [Direct messages, invited groups and chat settings](docs/channel-routing.md)
- [Microsoft Teams work account setup](teams/README.md)
- [Separate Mattermost conversations](docs/mattermost.md)
- [Alfred imports and two-way Jabber chats](docs/jabber.md)

## Site branding

The frontend reads the navbar name and browser tab suffix from
`/branding/site.json` and serves the navbar logo and favicon as static SVGs.
For a local site, put these three public files in one directory readable by
the frontend container.

- `site.json` contains, for example, `{"name":"North Office","title":"Staff Portal"}`.
- `logo.svg` is the navbar image.
- `favicon.svg` is the browser icon.

Run `SITE_BRANDING_DIR=/absolute/path/to/branding ./local/start.sh` to mount
those files read-only. Omit the variable to use the bundled defaults.
Chat at `/chat/` shares the site name, tab suffix, logo and favicon. Rerun the launcher
after changing the site files to refresh the Chat title and web app manifest.
Only use trusted SVGs. Keep all credentials out of these files.

Deploy the backend, Jibre and Chat configuration together when switching
to the LiteLLM endpoint and the workspace and workspace-inbound MCP servers.
Re-enter personal keys under LiteLLM if they were saved under the older name.
