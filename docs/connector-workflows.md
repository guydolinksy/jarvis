# Connector workflows

Connecting a mailbox starts an authorized sync. A reply goes back through the verified account and conversation. A watched path in Alfred reports local changes without uploading the file. These behaviors come from different workflows, even when they share a protocol client.

## Where to change behavior

| User action | Trusted workflow | Responsibility |
| --- | --- | --- |
| Send a message | [Intent Classification](../skills/jarvis-intent-classification.json), [Sending Messages](../skills/jarvis-sending-messages.json) and [BE](../be/jarvis/skills/send_message/SKILL.md) | Evaluate the owner’s current rules, dispatch one authorized request and check recent history on the sending connection. |
| Reply to direct service mail | [Service inbox](../connector/email/skills/service_inbox/SKILL.md), [email delivery](../be/jarvis/skills/email_delivery/SKILL.md) and [Graph](../be/jarvis/skills/graph_inbox/SKILL.md) | Verify the sender, queue a private LibreChat turn once and reply in its original thread. |
| Sync an inbox | [Email](../connector/email/skills/inbox_sync/SKILL.md) and [BE](../be/jarvis/skills/) | Claim work, read bounded UID ranges, persist accepted pages and resume from the acknowledged checkpoint. |
| Receive a chat or choose a welcome button | [Slack](../connector/slack/skills/), [Mattermost](../connector/mattermost/skills/), [Telegram](../connector/telegram/skills/), [Teams](../connector/teams/skills/) and [Jabber](../connector/jabber/skills/) | Verify the account and chat, handle platform events, preserve cursor order and route through BE. |
| Watch a folder | [Monitor](../alfred/src/alfred/skills/monitor/SKILL.md) | Compare local metadata snapshots. Drop removed watches and retain the last successful baseline across read errors. |
| Deliver a collector batch | [Desktop upload](../alfred/src/alfred/skills/upload/SKILL.md) and [server artifacts](../connector/alfred/skills/artifacts/SKILL.md) | Match results by input position. A file path identifies one artifact per owner and device. Retry the original revision unchanged and replace its contents only with a newer revision. |
| Review a completed call | [Transcript submission](../connector/alfred/skills/transcript/SKILL.md) and [Transcript Review](../skills/transcript-review.json) | Reuse Alfred’s queued transcript ID for storage and one private inbound request. An identical retry can finish an interrupted submission without starting a second review. |

The application imports a fixed Python entry point under each workflow’s `scripts/` directory. Its adjacent `SKILL.md` explains the policy, state and failure handling. Changes to executable behavior require changing the Python implementation. A user-supplied skill, chat message or file cannot register a Python module.

The editable [LibreChat skills](../skills/) govern model decisions. [Conversations](../skills/jarvis-conversations.json) interprets messages and quoted context. [Task Management](../skills/task-management.json) selects, orders and cites open work. [Storage](../skills/jarvis-storage.json) records explicit owner defaults in the owner’s existing private preferences file by affected skill. These choices cannot grant access or approve a send. Import and review updates through [Resources](resource-library.md). Existing personal copies and saved schedule prompts stay intact.

## Session and state boundaries

BE owns authorization and the encrypted account settings. Its [service grant issuer](../be/jarvis/skills/service_grants/scripts/service.py) publishes an encrypted reference for each configuration version. Slack uses separate bot and app grants. Each grant lasts 60 seconds from issuance and a configuration read can reuse a sufficiently fresh grant. The [session broker](../common/src/jarvis_common/sessions.py) checks expiry at lookup even if MongoDB has yet to remove the record. Grant expiry limits secret retrieval. It does not sign a running provider session out every minute.

For collection, the broker checks the claimed job. For personal sends, it verifies the current owner, configuration, destination and send permission before dispatch. The private request carries no password. Protocol code receives a scoped credential or initialized client. Keep database access and deployment keys in the trusted host. Host and adapter share a process, so this separation alone provides no sandbox against untrusted Python.

Alfred uses the signed-in user’s native credential store. The [desktop host](../alfred/src/alfred/core.py) supplies the paired session for upload and reverse MCP. For local MCP calls, the desktop resolves any route-specific bearer token from the OS vault and supplies it to the local server. Jarvis receives only advertised prefixes and tool responses. Collector queues and checkpoints stay on the device. Neither an unavailable vault nor an uncertain send justifies changing identity or repeating a write.

## Release and recovery

Ship BE, the bundled common package and the six worker images together. A new broker rejects an old grant without expiry. Fetch the current configuration before opening a session. Existing service records get a bounded grant on the next authorized fetch. Keep encrypted settings, configuration IDs, cursor stores and data volumes in place. No bulk credential cleanup is part of rollout.

Keep one active poller per configured account. Resume collection at the last accepted page and check unresolved delivery outcomes before taking further action. For a rollback, restore matching host and worker versions together and retain the same storage. See [networking](connector-networking.md) for the private routes and key configuration.
