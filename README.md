# Jarvis

The application connects organization-managed data sources and messaging services to Chat. See the [server plan](JARVIS-SERVER-PLAN.md) for the architecture.

The local environment includes [LiteLLM setup and account instructions](local/README.md#local-litellm).

For a concrete guide to how a message, mailbox page or desktop file reaches Jarvis, see [Connector workflows](docs/connector-workflows.md). The guide distinguishes the skills you can edit in Chat from the Python workflows shipped with Jarvis and Alfred.

## Personal history

Ask Jarvis about a topic or review what arrived since a specific time. The [Conversations skill](skills/jarvis-conversations.json) uses the same private search tool for both. Imported originals in RustFS and their Elasticsearch entries share one retention window, 90 days by default. Revoking a source removes access through that connection. [Personal files](skills/jarvis-storage.json) and the [Morning Brief task list](skills/task-management.json) have a separate lifetime.

## Calendar

Open **Calendar** to browse your private schedule. Select an event to see its organizer, invitees and their responses, importance, privacy, recurrence and other event details. The tab is read-only. Each occurrence is a separate stored event. Changes affect only the selected item. Manage events through Jarvis MCP using the [Jarvis - Calendar skill](skills/jarvis-calendar.json). Calendar data stays in Jarvis MongoDB, outside general search.

## Resource library

In **Overview → Skills**, administrators can export a skill as JSON or select several skill files in one import. Review the allowed groups and onboarding modes before saving. Each file creates a separate skill, even if the name already exists.

Open **Resources** to compare [available skills](docs/resource-library.md) with your native LibreChat skills. Add a missing skill or pull a changed version after reviewing your own edits. Agents and prompt templates remain personal Jarvis copies. The application checks access again whenever you browse, open or pull a shared item.

## Restrictions

Save category, connection and channel rules independently for **Send as Me** and **Send as 🧞**. Jarvis stores these settings for your account. Connectors do not enforce them yet.

### Onboarding skills

In **Overview → Skills**, import [Jarvis](skills/jarvis.json) with **Auto use** and [Jarvis - Conversations](skills/jarvis-conversations.json) with **Auto install**. The overview directs LibreChat to the conversation skill on each turn. MCP initialization only points to installed skills.

Import [Alfred](skills/alfred.json), [Mattermost](skills/mattermost.json), [Outlook](skills/outlook.json) or [Email](skills/email.json) in **Overview → Skills**. Each file defaults to **Highlight in onboarding**. Jarvis installs each selected skill before sending the welcome. Choosing a highlight starts a private LibreChat turn. Review the Default audience and group overrides before saving. The links use your public Jarvis address. A skill opens setup and grants no mailbox or channel access by itself.

The [Alfred skill](skills/alfred.json) links to Windows, macOS and Linux downloads served by FE under `/static/alfred/`. See [publishing the installers](docs/onboarding.md#publish-alfred-installers). Outlook uses the local collector. In **My Connections**, configure each [email connector](connector/email/) separately. **Allow send** starts off. Enable it to send from your own mailbox with the IMAP password or a separate SMTP password. Only administrators select servers and ports. Choose a single import path for each mailbox.

## Messaging

Connector source lives under [connector/](connector/). The [Alfred desktop client](alfred/) includes a local Outlook collector. The [Alfred server connector](connector/alfred/) handles device pairing and revocation through the Jarvis API. See the [desktop requirements](MURMUR-CLIENT-PLAN.md#alfred-requirements).

[Local Compose](local/README.md) starts Slack, Cisco Jabber, Mattermost, Teams and Telegram connectors by default. In **Overview → Connectors**, enter the account and connection settings for each platform you want to use. Starting a connector alone does not connect it to a platform.

For [Slack](connector/slack/README.md), enable Socket Mode and interactivity in the Slack app. Every Slack connection requires both a bot token and an app-level token with `connections:write`. See [onboarding actions](docs/onboarding.md#choose-a-skill-from-a-welcome) for how each platform handles selections.

For [Telegram](connector/telegram/README.md), add a bot in **Overview → Connectors**. With a **Default** cohort configured, anyone who sends the bot a private text or presses **Start** can onboard using their Telegram ID. Under **Overview → Skills**, add **Default** and choose **Highlight in onboarding** to install the skill and include its message in the welcome. Users who want to connect a domain account can use **My Connections → Link Accounts**.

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
- [Microsoft Teams work account setup](connector/teams/README.md)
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

Deploy BE, Jibre, the [MCP service](mcp/README.md), LibreChat configuration and the matching connector images together. Onboarding configures the user's personal Jarvis credential automatically. The single `jarvis` server at `/api/mcp` uses it for web chats and connector turns.
Re-enter personal keys under LiteLLM if they were saved under the older name.
