# Direct messages and invited groups

Local Compose starts all four connectors by default. Configure each platform in **Overview → Connectors** before use.

In Helm, enable the desired connectors via `slack.enabled`, `mattermost.enabled`, `jabber.enabled` and `teams.enabled`. All default off. Keep the onboarding worker running for directory refresh and queued delivery. Receiving invited chats, sending an admin-requested onboarding DM and importing personal history are independent capabilities. See the connector guides for available channel types and permissions. Slack DM scopes alone are insufficient for groups.

Use the same OIDC issuer for Jarvis and LibreChat. Configure the shared registration once in the LibreChat Secret. Configure integrations in Jarvis via `/api/v1/settings/{platform}`. Saving each account activates sending and receiving immediately, subject to authorization. Remove it via `DELETE /api/v1/settings/{platform}/{config_id}` to stop both. Each account has its own credentials, routes and cursors. No per-user mapping is required.

| Platform | Dedicated service settings | Trusted instance and sender ID |
| --- | --- | --- |
| slack | team_id, user_id, token with `im:read`, `im:history`, `users:read` and `users:read.email` | Workspace team_id and stable Slack user ID |
| mattermost | Public site URL including any path prefix and dedicated account token in Overview → Connectors. Verify the returned account before saving. | Verified HTTPS site URL and stable Mattermost user ID. Local development permits its exact loopback URL. |
| teams | In the Teams admin UI, enter the dedicated work account username, password and allowed outbound email addresses. Select the Teams Web region here only (`emea` by default, `amer` or `apac`). See the [Teams guide](../teams/README.md). | Service account email and native Teams user ID |
| jabber | Enter the host, account JID, password, directory search JID and allowed outbound recipients in the admin UI. | Lowercase Cisco host and bare sender JID |

GS queries members of explicitly configured groups. It does not
resolve or publish platform account IDs. Each connector checks its own
instance for an unambiguous, trusted identity match in both directions.
BE supplies unambiguous normalized email addresses over the internal API.
Each connector posts a short-lived snapshot of verified native IDs to
`/api/v1/internal/{platform}/identities` for its instance and service account.
Resolve incoming senders and group members before forwarding the event.
For an invitation, resolve the intended user to a platform account and
open a direct channel even if the person has never contacted Jarvis.
Trim and casefold email addresses. Reject ambiguous or stale matches and any attempt to move a bound native ID to another LDAP user. Display names and message text are
insufficient evidence. A verified direct message records activity before LibreChat provisioning
finishes. A new sender starts onboarding with the winning cohort. A cohort with
Default selected also matches senders without directory groups. When no
cohort matches an unenrolled sender, the custom or default walk-in error goes back
through the receiving service. A message handled this way stays out of
LibreChat. The backend separately enforces account
bindings, organization scope and conversation access.

## Discovery and settings

Configured LDAP groups select one-time defaults during automatic enrollment. A messaging group is a real channel that Jarvis has joined. For every eligible member, persist the initial routing choice once when discovering that channel.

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

If a user deletes a mapped LibreChat conversation, the next eligible message starts a fresh conversation with a new ID. Later messages use that replacement. This applies independently to each recipient and channel. Leave deleted history behind and do not replay earlier messages. An archived chat, an ownership mismatch or a failed lookup does not establish deletion.

The onboarding worker verifies each recipient’s active identity, membership, chat setting and conversation ownership. It reserves a conversation when needed and freezes the parent message ID and deterministic user message ID. An empty chat uses the all-zero parent UUID. Group text retains the original sender.

The worker sends the owner’s email to Jibre’s private `POST /v1/token` endpoint. It verifies the returned owner ID and uses the native 60-second bearer token to submit the turn directly to LibreChat at `POST /api/agents/chat/LiteLLM`. LibreChat writes both turns using the owner’s history, prompt, personal credential and restricted `workspace-inbound` MCP tools. Relay only the result of a verified connector turn, including a safe notice for generation errors such as HTTP 429. Never forward answers generated directly in the LibreChat UI. Reply to a one-to-one message in the original DM and thread using the same service account. For group messages, send each eligible member’s result privately through their primary Jarvis connection, including the sender’s. Never post an answer in the group. Suppress echoes and duplicate sends.

Reconcile uncertain execution against the persisted user turn and its assistant reply. A token receipt alone does not prove delivery. Fail the affected delivery on conflicting history. Do not silently rebase a turn or repeat uncertain tool calls.

## Primary connection

Choose a Jarvis account in **My connections** to receive private answers triggered by group messages. This choice applies across platforms and is independent of personal history imports. It does not change which groups are active. This also applies to your own posts in the group.

The first verified direct message that activates a user sets the primary connection. If no primary is set, Jarvis sends the private answer to the user through the eligible accounts used for onboarding. Mattermost, Teams, Jabber and Slack each use direct messages. The first verified DM back selects that connection. A manual selection takes precedence over later messages.

If the primary is definitively unreachable, Jarvis clears it and falls back to the other eligible accounts. A timeout or missing confirmation does not establish failure. Jarvis does not resend an answer whose delivery is uncertain.

Rotating credentials on the same service account preserves the primary selection, conversation and read position. Saving an edit updates configuration only. It sends no messages and makes no verification requests. After a server or service account change, the next message that needs the existing DM triggers verification of the chat, user identity and available message evidence before resuming. It does not create a DM or send a message to verify continuity. A matching channel ID alone is insufficient. If a real delivery reports that the primary chat does not exist, clear the affected primary and send the answer through all eligible default DMs. The same service may resolve a fresh DM if the chat disappeared but the recipient is still reachable. Exclude a service that definitively rejects the recipient. Continue using default DMs until the user responds. A missing source post or thread does not prove that its chat is gone. Ambiguous evidence does not authorize a transfer or broadcast.

## Direct messages

Slack, Teams and Mattermost use native DM IDs. Jabber uses the peer’s bare JID within the service account. A linked onboarding DM continues its seeded conversation. Other DMs create a conversation on the first eligible message. Automatic and repeat onboarding target each configured account on deployed platforms independently of previous user chats. An administrator can also request a direct onboarding message via `POST /api/v1/settings/{platform}/{config_id}/onboard`. HTTP 202 confirms acceptance only. Map the DM before sending and never blindly retry an uncertain send. A reply is scoped to its inbound event. This does not authorize unrelated sends or [importing personal history](onboarding.md).

[Back to the deployment overview](../README.md#deployment)
