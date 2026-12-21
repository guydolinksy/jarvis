# Direct messages and invited groups

Enable the desired connectors via `slack.enabled`, `mattermost.enabled` and `jabber.enabled`. All default off. Keep the onboarding worker running for directory refresh and queued delivery. Receiving invited chats, sending an admin-requested onboarding DM and importing personal history are independent capabilities. See the connector guides for available channel types and permissions. Slack DM scopes alone are insufficient for groups.

Use the same OIDC issuer for Jarvis, LibreChat and the connected platforms. Configure the shared registration once in the LibreChat Secret. Configure integrations in Jarvis via `/api/v1/settings/{platform}`. Set `enabled` and opt into `receive_enabled` separately. Administrators configure the service account once. No per-user mapping is required.

| Platform | Dedicated service settings | Trusted instance and sender ID |
| --- | --- | --- |
| slack | team_id, user_id, token with `im:read`, `im:history`, `users:read` and `users:read.email` | Workspace team_id and stable Slack user ID |
| mattermost | base_url matching MATTERMOST_URL, user_id, token | HTTP or HTTPS base_url and stable Mattermost user ID |
| jabber | host, jid, password, JABBER_SEARCH_JID for directory lookup, allowed_recipients for outbound sends | Lowercase Cisco host and bare sender JID |

GS discovers directory users and their monitored memberships. It does not
resolve or publish platform account IDs. Each connector checks its own
instance for an unambiguous, trusted identity match in both directions.
BE supplies unique trusted directory email addresses over the internal API.
Each connector posts a short-lived snapshot of verified native IDs to
`/api/v1/internal/{platform}/identities` for its instance and service account.
Resolve incoming senders and group members before forwarding the event.
For an invitation, resolve the intended user to a platform account and
open a direct channel even if the person has never contacted Jarvis.
Reject ambiguous or stale matches. Display names and message text are
insufficient evidence. BE enforces organization, issuer, enrollment and
conversation access independently of platform lookup.

## Discovery and settings

OIDC groups select one-time defaults during automatic enrollment. A messaging group is a real channel that Jarvis has joined. For every eligible member, persist the initial routing choice once when discovering that channel.

| Personal policy | Newly discovered group | Previously discovered group |
| --- | --- | --- |
| Opt out (default) | Active | Keep saved choice |
| Opt in | Inactive | Keep saved choice |

In Jarvis Settings, search discovered chats and toggle one or select several. The floating bar shows the selected count. **Enable all** and **Disable all** apply only to the selection. An action is disabled when every selected chat already has that state. These controls leave DMs unchanged.

## Delivery contract

1. Register a group through `POST /api/v1/internal/{platform}/channels` with revision, instance, native channel ID, channel type `group`, name and complete stable member IDs. Refresh membership at least every five minutes. Report lost access with an empty member list. Never infer membership from recent speakers.
2. Submit one `POST /api/v1/internal/{platform}/inbound` per message with the same channel evidence, sender, stable message ID, UTC occurrence time, text and optional thread. Include Jarvis and the sender in the authoritative roster. Suppress Jarvis echoes. Retry an uncertain inbound submission with the same ID.
3. The backend queues one delivery per verified onboarded member with that chat active. The sender, channel creator and owner have no special privileges. Validate each recipient independently and recheck access before delivery. If the roster cannot be verified, withhold group delivery.
4. Scope the conversation to organization, service account, platform, instance, actual channel and recipient. Discovery alone creates no conversation. The first eligible turn reserves a mapping. Retries reuse it and deduplicate per recipient. Threads and commands cannot redirect messages. Back up mappings, settings and queues alongside conversations.

For example, if two members enable a room and a third disables it, a message from the third member reaches the first two members’ separate conversations. Each uses its owner’s saved prompt or copied onboarding default and personal LiteLLM credential. A different room starts fresh histories.

## Agent execution

The onboarding worker verifies each recipient’s active identity, membership, chat setting and conversation ownership. It reserves a conversation when needed and freezes the parent message ID and deterministic user message ID. An empty chat uses the all-zero parent UUID. Group text retains the original sender.

For each authorized request the worker obtains a short-lived, single-use token from Jibre’s private `POST /v1/token` endpoint with purpose `chat`. It sends the turn to LibreChat’s private `POST /api/agents/chat/LiteLLM` handler. LibreChat writes both turns using the owner’s history, prompt, personal credential and restricted `workspace-inbound` MCP tools. Keep responses in LibreChat.

Reconcile uncertain execution against the persisted user turn and its assistant reply. A token receipt alone does not prove delivery. Hold conflicting histories for review and never silently rebase a turn or repeat uncertain tool calls.

## Direct messages

Slack and Mattermost use native DM IDs. Jabber uses the peer’s bare JID within the service account. A linked onboarding DM continues its seeded conversation. Other DMs create a conversation on the first eligible message. Automatic and repeat onboarding target administrator-enabled services independently of previous user chats. An administrator can also request a direct onboarding message via `POST /api/v1/settings/{platform}/onboard`. HTTP 202 confirms acceptance only. Map the DM before sending and never blindly retry an uncertain send. Group routing does not authorize sending replies or [importing personal history](onboarding.md).

[Back to the deployment overview](../README.md#deployment)
