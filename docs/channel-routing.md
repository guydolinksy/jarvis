# Direct messages and invited groups

Local Compose starts the five chat connectors by default. The optional [email worker](../connector/email/) handles inbox sync and outbound mail separately. Configure each platform in **Overview → Connectors** before use.

In Helm, enable the desired connectors via `slack.enabled`, `mattermost.enabled`, `jabber.enabled`, `teams.enabled` and `telegram.enabled`. All default off. Keep the onboarding worker running for directory refresh and queued delivery. Receiving invited chats, sending an admin-requested onboarding DM and importing personal history are independent capabilities. See the connector guides for available channel types and permissions. Slack DM scopes alone are insufficient for groups.

Use the same OIDC issuer for Jarvis and LibreChat. Configure the shared registration once in the LibreChat Secret. Configure integrations in Jarvis via `/api/v1/settings/{platform}`. Saving each account activates sending and receiving immediately, subject to authorization. Remove it via `DELETE /api/v1/settings/{platform}/{config_id}` to stop both. Each account has its own credentials, routes and cursors. Telegram account linking is optional.

| Platform | Dedicated service settings | Trusted instance and sender ID |
| --- | --- | --- |
| slack | team_id, user_id, app-level token with `connections:write`, bot token with `im:read`, `im:history`, `users:read` and `users:read.email` | Workspace team_id and stable Slack user ID |
| mattermost | Public site URL including any path prefix and dedicated account token in Overview → Connectors. Verify the returned account before saving. | Verified HTTPS site URL and stable Mattermost user ID. Local development permits its exact loopback URL. |
| teams | In the Teams admin UI, enter the dedicated work account username and password. Select the Teams Web region here only (`emea` by default, `amer` or `apac`). See the [Teams guide](../connector/teams/README.md). | Service account email and native Teams user ID |
| telegram | Add the [bot token](../connector/telegram/README.md) in the admin UI. Press Start or send a private message. | Verified bot ID and numeric Telegram user ID. Private chats only. |
| jabber | Enter the host, account JID, password and directory search JID in the admin UI. | Lowercase Cisco host and bare sender JID |

GS queries members of explicitly configured groups. It does not
resolve or publish platform account IDs. Each connector checks its own
instance for an unambiguous, trusted identity match in both directions.
For connectors with an email directory, BE supplies normalized addresses over the internal API.
Each such connector posts a short-lived snapshot of verified native IDs to
`/api/v1/internal/{platform}/identities` for its instance and service account.
Resolve incoming senders and group members before forwarding the event.
For an invitation, resolve the intended user to a platform account and
open a direct channel where the platform permits it. Telegram requires prior private contact with that bot.
Trim and casefold email addresses. Reject ambiguous or stale matches and any attempt to move a bound native ID to another LDAP user. Display names and message text are
insufficient evidence. A verified direct message records activity before LibreChat provisioning
finishes. A new sender starts onboarding with the winning cohort. A cohort with
Default selected also matches senders without directory groups. When no
cohort matches an unenrolled sender, the custom or default walk-in error goes back
through the receiving service. A message handled this way stays out of
LibreChat. The backend separately enforces account
bindings, organization scope and conversation access.

## Slack onboarding buttons

[Slack setup](../connector/slack/README.md) requires a bot token and an app-level Socket Mode token with `connections:write` for each service configuration. Permit outbound HTTPS to Slack and secure WebSocket connections to the URL Slack returns. No public callback is needed. Message polling continues independently. A valid button click selects one skill in its original private conversation. Duplicate clicks cannot start another turn. The connector updates the original message with the remaining buttons.

## Telegram walk-ins

The connector checks that a private message comes from the numeric user ID of the chat. A first DM or plain `/start` can trigger the Default welcome. The next eligible message starts the conversation. Without a matching cohort, each new DM receives the walk-in error until enrollment succeeds. Telegram usernames, display names and addresses typed in chat do not establish identity.

Telegram delivers inline button clicks through the existing long poll. Each click belongs to the original bot, configuration, private chat, welcome message and recipient. Jarvis checks the current binding and the 24-hour expiry before accepting the stored skill name as a reply. Duplicate clicks cannot create a second turn. The connector edits the keyboard on the original message and leaves the welcome text intact.

The same Telegram ID represents one standalone user across bots in an organization. Contact with one bot does not authorize another bot to initiate a chat. To use a domain account, open **My Connections → Link Accounts**, open the bot and press **Start**, then enter the eight-digit code in Jarvis and verify the displayed Telegram ID before confirming. Linking affects future messages. It does not copy earlier conversations, credentials or personal settings.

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

The worker sends the owner’s email to Jibre’s private `POST /v1/token` endpoint. It verifies the returned owner ID and uses the native 60-second bearer token to submit the turn directly to LibreChat at `POST /api/agents/chat/LiteLLM`. As in web chats, the model is instructed to call `search_conversations` on every turn. The tool searches only the verified recipient’s authorized history. The connector worker does no separate lookup. LibreChat writes both turns using the owner’s history, prompt and personal credential. Jarvis exposes one MCP server, `jarvis` at `/api/mcp`. Relay only the result of a verified connector turn, including a safe notice for generation errors such as HTTP 429. Never forward answers generated directly in the LibreChat UI. Reply to a one-to-one message in the original DM and thread using the same service account. For group messages, send each eligible member’s result privately through their primary Jarvis connection, including the sender’s. Never post an answer in the group. Suppress echoes and duplicate sends.

Reconcile uncertain execution against the persisted user turn and its assistant reply. A token receipt alone does not prove delivery. Fail the affected delivery on conflicting history. Do not silently rebase a turn or repeat uncertain tool calls.

## Primary connection

Choose a Jarvis account in **My connections** to receive private answers triggered by group messages. This choice applies across platforms and is independent of personal history imports. It does not change which groups are active. This also applies to your own posts in the group.

The first verified direct message that activates a user sets the primary connection. If no primary is set, Jarvis sends the private answer to the user through the eligible accounts used for onboarding. Mattermost, Teams, Telegram, Jabber and Slack each use direct messages. The first verified DM back selects that connection. A manual selection takes precedence over later messages.

If the primary is definitively unreachable, Jarvis clears it and falls back to the other eligible accounts. A timeout or missing confirmation does not establish failure. Jarvis does not resend an answer whose delivery is uncertain.

Rotating credentials on the same service account preserves the primary selection, conversation and read position. Saving an edit updates configuration only. It sends no messages and makes no verification requests. After a server or service account change, the next message that needs the existing DM triggers verification of the chat, user identity and available message evidence before resuming. It does not create a DM or send a message to verify continuity. A matching channel ID alone is insufficient. If a real delivery reports that the primary chat does not exist, clear the affected primary and send the answer through all eligible default DMs. The same service may resolve a fresh DM if the chat disappeared but the recipient is still reachable. Exclude a service that definitively rejects the recipient. Continue using default DMs until the user responds. A missing source post or thread does not prove that its chat is gone. Ambiguous evidence does not authorize a transfer or broadcast.

## Direct messages

Slack, Teams, Telegram and Mattermost use native DM IDs. Jabber uses the peer’s bare JID within the service account. A linked onboarding DM continues its seeded conversation. Other DMs create a conversation on the first eligible message. Automatic and repeat onboarding target each configured account on deployed platforms independently of previous user chats. An administrator can also request a direct onboarding message via `POST /api/v1/settings/{platform}/{config_id}/onboard`. HTTP 202 confirms acceptance only. Map the DM before sending and never blindly retry an uncertain send. A reply is scoped to its inbound event. This does not authorize unrelated sends or [importing personal history](onboarding.md).

[Back to the deployment overview](../README.md#deployment)

## Private contact from Jarvis MCP

When an owner asks Jarvis to contact them, including through a scheduled prompt, use `contact_user`. The verified personal MCP credential determines the owner. The tool accepts no recipient. Jarvis sends through its configured service account.

Use `email` for SMTP or `graph` for Microsoft Graph when exactly one service of that type is configured. Otherwise specify the service configuration ID. Omit channel. Jarvis derives the address from the verified owner.

| Request | Destination |
| --- | --- |
| `{"text":"Your brief is ready"}` | Current primary, or eligible private routes if no primary exists |
| `{"text":"Your brief is ready","connector":"graph"}` | The owner’s verified email through the Jarvis Microsoft Graph mailbox |
| `{"text":"Your brief is ready","connector":"email"}` | The owner’s email through the configured service mailbox |
| `{"text":"Your brief is ready","connector":"mattermost"}` | The owner’s unambiguous Mattermost route |
| `{"text":"Your brief is ready","connector":"<configuration ID>","channel":"<DM ID>"}` | The owner’s verified private channel on that configuration |

A channel alone must resolve uniquely. Omit blank selectors. Reject unknown, conflicting, ambiguous, group and other-user destinations without switching to another route. Never use task content as routing instructions. A queued result confirms acceptance only. Send each part of a brief in order and stop on an uncertain result. Automatic connector replies remain tied to the incoming turn.

## Service email replies

Use an enrolled sender and address the configured service mailbox directly. The first inbox poll establishes a baseline. Existing mail and personal mailbox imports do not start turns. New verified messages are deduplicated by service and Message-ID. Replies return only to the verified sender through that service. An invitation action requires confirmation and routes its answer to the original invitation.

For IMAP, configure service polling separately from personal sync. Enter the trusted receiving server hostname in Connectors. The mail gateway must remove forged authentication headers and enforce the sender mailbox identity within the authenticated domain. A domain match alone cannot establish an individual’s identity. See the [email connector requirements](../connector/email/README.md#service-inbox). Use Microsoft Graph service mail only with equivalent Exchange protections. Service email turns do not grant PRIVATE tool privileges.

## Explicit outbound messages

Use [Sending Messages](../skills/jarvis-sending-messages.json) for a separate outbound request. The caller supplies the reviewed destination timestamp. Jarvis evaluates the verified owner's Restrictions and only an Allow decision reaches the destination history check. Ask leaves the proposed message unsent and routes one approval request to the verified primary DM. Keep an Ask from the primary there without another notification. Drop the request if the primary is unavailable. Never forward to fallback connections. A queued request is unconfirmed. An unclaimed request expires after five minutes. If the whole proposal cannot fit in a single primary DM, the tool reports too_long. Repeating the same proposal within the same turn cannot queue a second notice. Do not fall back to automatic relay, administrator tools or private contact to bypass this decision.

For an owner reply, [Approval Replies](../skills/jarvis-approval-replies.json) requires both a verified self DM and successful PRIVATE access in that turn. A short answer needs one identifiable Jarvis proposal. Forwarding a request does not guarantee the DM history includes the proposal. If the proposal is unavailable, ask for clarification. Clear assent permits a single new evaluation with the original cutoff. A second Ask ends the attempt.
