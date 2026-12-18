# Jarvis

Jarvis connects organization-managed data sources and messaging services to LibreChat. See the [server plan](JARVIS-SERVER-PLAN.md) for the architecture.

## Resource library

Browse [skills, agents and prompt templates](docs/resource-library.md) shared with your current OIDC groups. Pull an item to save a personal copy. Later edits to the shared item leave that copy unchanged. Jarvis checks access again whenever you browse, open or pull a shared item.

## Messaging

Invite Jarvis to a supported group chat to route messages to each eligible member’s own LibreChat conversation. Members manage their chats independently in Jarvis Settings. New groups start active unless the member chooses opt-in. Changing this preference leaves previously discovered chats unchanged.

Administrators can search the [Overview user table](docs/onboarding.md#overview-and-repeat-onboarding) and repeat onboarding for one or more users. Both automatic and repeat onboarding use administrator-enabled Jarvis services. Personal history imports require their own authorization and credentials. Inviting Jarvis grants no access to personal history.

## Deployment

For development on macOS, follow the [local Docker Desktop guide](local/README.md) and the
[step-by-step mock OIDC sign-in instructions](local/README.md#sign-in-with-the-mock-oidc-provider).

For Kubernetes, start with the [Helm chart](chart/Chart.yaml), [default values](chart/values.yaml) and [site example](chart/site.example.yaml).

Use one release per dedicated namespace. All Jarvis resources and bundled dependencies follow the Helm release namespace. Select it with `--namespace` so that parent and upstream charts agree. The chart creates no namespace or ingress controller. Supply a NetworkPolicy-capable network plugin, a metrics server if autoscaling is enabled, and shared ReadWriteMany storage for multi-replica LibreChat.

- [Offline packaging and image pins](docs/offline-packaging.md)
- [Site configuration](docs/helm-deployment.md)
- [Connector gateway and egress](docs/connector-networking.md)

## Application configuration

- [Group onboarding and personal mining](docs/onboarding.md)
- [Personal prompts and owner inference](docs/owner-inference.md)
- [Direct messages, invited groups and chat settings](docs/channel-routing.md)
- [Separate Mattermost conversations](docs/mattermost.md)
- [Alfred imports and two-way Jarvis Jabber chats](docs/jabber.md)
