# Telegram connector

Jarvis supports private text messages through dedicated Telegram bots. Each saved
configuration runs its own long poll, with its own credential, account and
cursor. Group and channel posts are ignored because the Bot API cannot supply a
complete membership list. Edited messages, attachments and bot messages are
also ignored.

## Set up a bot

1. Create a dedicated bot with [BotFather](https://core.telegram.org/bots/features#botfather).
   Keep the token private. Stop any other poller and remove any existing webhook
   for this bot before using Jarvis. The connector does not delete webhooks.
2. In Jarvis administration, add a Telegram connection and enter the bot token.
   Set the required poll interval (`poll_interval_seconds`) to a whole
   number from 1 to 20 seconds.
   Save one configuration per bot. Saving starts sending and receiving.
3. Configure a **Default** cohort for walk-ins and set its welcome message.
   Users can now press **Start** or send a private text message to the bot.
   They need no domain account, email address or prior Jarvis sign-in.
4. To set a default onboarding action for a skill, add **Default** to its
   **Allowed groups** table. Choose a mode from that row's dropdown.

   - **Available in UI** (`pull`) lets users get the skill from the catalog.
   - **Auto install** (`push`) silently installs a personal copy in LibreChat.
   - **Highlight in onboarding** (`option`) automatically installs a personal
     copy before the welcome and adds a message and button for the skill.
     Only this mode enables the message editor and requires text. Switching
     modes preserves the text.
   - **Auto use** (`always`) silently installs a personal copy and sets
     LibreChat's native `alwaysApply` flag to `true`.

   Automatic installation preserves personal edits. Jarvis considers all
   three installation modes on Default for everyone at onboarding, including
   directory users. Default uses its cohort priority or ranks last if no
   Default cohort exists. Remove the row to withdraw access through Default.

   Jarvis selects one row per skill. The lowest priority number wins among
   matching rows. Directory groups without a cohort priority are ignored.
   For example, **Available in UI** at priority 1 suppresses any Default
   installation at priority 5. Equal priorities have no tie-breaker.
   Import and export follow the same rules for `always` and `push` while
   preserving the selected mode and saved message.

In a **Highlight in onboarding** message, use Markdown links such as
`[Alfred for Windows](https://jarvis.example/static/alfred/Alfred-Setup.exe)` or
`[Connect](http://localhost:8080/?platform=mattermost#connections)`.
Telegram displays each label as a clickable link. Use absolute HTTP or HTTPS
destinations reachable from the recipient's device. The rest of the message
stays plain text. Opening a link leaves the skill button available.

## Start a private chat

The first message that enrolls you triggers the welcome. Send your question
in a subsequent message. Default skill settings do not enroll users.
Directory enrollment still requires a matching configured group. If no cohort
matches a walk-in, Jarvis returns the configured or fallback error. Adding a
Default cohort does not send a welcome on its own. Send a new message to enroll.

Jarvis identifies a standalone user by organization and verified numeric
Telegram user ID across bots. Each bot keeps its own private conversation and
delivery route. A display name, username or email supplied in chat cannot
establish identity. Default adds no LDAP membership and grants no other
group resources, agents or templates.
Use `/skills` to list available skills and `/skill <name>` to request one.

## Welcome buttons

Each highlighted skill has a button in the same order as the welcome text.
Tap a button within 24 hours to send `Onboard skill <name>` as a normal,
visible user message in your private LibreChat conversation. Jarvis uses
the saved skill name, for example `Onboard skill Email`. Confirming an
onboarding action link on platforms that use links sends the same message.
Jarvis forwards typed replies unchanged. Neither a button click, a link
confirmation nor a typed reply installs a skill.

Each button works once. The other buttons stay in order and the keyboard
disappears after the last click. A welcome without highlighted skills has
no keyboard.

Jarvis splits lists longer than 100 skills into batches of up to 100. Each
keyboard appears on the last message of its batch. The bot polls for button
clicks alongside private messages. No webhook or additional MongoDB access
is needed. Jarvis checks the current account binding, bot, configuration,
private chat and original welcome message before accepting a click.

If Telegram cannot update the keyboard, a used button may remain visible.
Tapping it again refreshes the keyboard without sending the skill twice.
The connector retries a transient keyboard edit once using fresh server
state and skips the retry if Telegram requires more than five seconds of
backoff. It never resends a welcome or a skill request to repair the display.

## Link a domain account (optional)

You can link accounts even if you already use the bot. Sign in to Jarvis,
open **My Connections** and choose **Link Accounts** for the bot. Open the
one-time link with your own Telegram account and press **Start** in private.
Keep the link secret. Do not share it or open a link sent by someone else.
Enter the verification code from the bot only on the signed-in Jarvis page
where you started linking. Verify the numeric Telegram ID before confirming.
If the ID is unfamiliar, do not confirm. Never send the code in chat.

The start command alone grants no domain access. Linking affects future
messages only. Earlier conversations and credentials stay with their original
accounts. An existing domain link cannot be silently reassigned.

Rotate a token for the same bot to keep its established conversations. A
different bot cannot prove continuity with an old bot's DM using a numeric
peer ID alone. Use a separate configuration and start a private chat with the
new bot. Removing a configuration stops its worker. Jarvis user deletion
removes the corresponding binding.

## Trusted workflows

`connector.py` supervises one Bot API long poll and one reply loop per
configuration. It also serves the private HTTP routes. `runtime.py` validates
the backend origin, trust bundle and active configuration. During session
setup the host immediately resolves the fresh 60-second service grant through
`jarvis_common.sessions.service_credential_async`. Only the scoped bot token
goes to `bot.py`, which implements Telegram transport and formatting.
The shared resolver needs the MongoDB and key settings below. A missing,
expired or user-scoped grant prevents session creation.

The host imports local Python workflows directly. The accompanying policies
describe their triggers and recovery rules.

- [Inbound messages](skills/inbound/SKILL.md) validate private updates and handle linking notices.
- [Onboarding](skills/onboarding/SKILL.md) prepares ordered welcomes.
- [Buttons](skills/buttons/SKILL.md) binds posts and reconciles callback state.
- [Delivery](skills/delivery/SKILL.md) serializes service sends and claimed replies.

The host saves the cursor after each handled update. Workflow scripts share
the active bot's send lock. Telegram has no personal collection worker.

## Deployment

Build from the repository root with
`docker build -t jarvis-telegram:local -f connector/telegram/Dockerfile .`.
Run one replica with outbound HTTPS access to `api.telegram.org`, private
access to Jarvis and read-only MongoDB access. The image runs
`python -B connector.py` in `/app` as UID 10001. Keep ports 8000 and 8091
internal with no public ingress. Restrict access to the backend. These
listeners and the connector's requests to private backend port 8000 use
no service bearer.
Compose enables Telegram by default. In Helm set `telegram.enabled=true`.
On the backend set `TELEGRAM_URL` to the private connector origin,
for example `http://telegram:8000` in Compose.

| Connector variable | Purpose |
| --- | --- |
| `JARVIS_URL` | Backend HTTP or HTTPS origin, for example `http://be:8000` |
| `JARVIS_CA_FILE` | Optional PEM trust bundle loaded at startup, including with HTTP backend URLs |
| `CREDENTIAL_KEY` | Telegram-only key for decrypting bot credentials in MongoDB |
| `MONGO_URL` | MongoDB URI granting find access only to `jarvis.connector_credentials` |
| `REQUIRE_OPT_IN_CHANNELS` | JSON string array, default `[]`. No effect on private chats |

Set `CREDENTIAL_KEY` to the same random secret of at least 32 ASCII characters
as the backend's `telegram` entry in `CONNECTOR_CREDENTIAL_KEYS`. Supply only
that entry to this connector. The key stays local and is never sent in
request headers. Bot tokens belong in Jarvis admin
settings. Avoid HTTP request logging because Telegram embeds tokens in URLs.

## Bot messages and invitations

On port 8000, send a JSON object with `Content-Type: application/json` and
exactly one `X-Jarvis-Config-Id` header identifying an active configuration.

- `POST /message` takes four strings. Set `recipient` to the verified numeric
  Telegram user ID, `instance` to `api.telegram.org`, `account` to the bot's
  numeric ID and `text` to the private message.
- `POST /onboarding` takes the same fields with the cohort welcome in `text`.
  Include ordered `skills` objects with `name` and `message`, and a parallel
  `callback_data` array with one distinct action token per skill. Send two
  empty arrays for a welcome without skills.

Both routes return HTTP 200 with a single JSON field, `status`. A value of
`success` means Telegram accepted the submission. Delivery is not guaranteed.
`failure` indicates rejection. Treat `unconfirmed` or a lost response as an
uncertain or partial send and do not replay it.

## MCP send_message

Telegram cannot currently deliver an explicit MCP `send_message` request.
Automatic replies, invitations and `contact_user` keep their existing routes.

BE authorizes the private destination and calls private `POST /send` on port
8091 with exactly six strings. Supply the verified Jarvis `user_id`, exact
bot `config_id`, numeric private peer ID in `channel`, proposed `text`,
ISO 8601 timestamp with offset in `at` and sender in `as`. Supply no credentials.

- `me` returns HTTP 501 `unsupported`. Linking proves identity without granting
  personal sending permission.
- `assistant` uses the active bot's `getChat` to verify the private peer.
  A pinned message from that chat dated strictly after `at` returns HTTP
  409 `stale`. Otherwise the connector returns HTTP 424
  `freshness_unavailable`, including on lookup failure. The chat snapshot
  and inbound update queue cannot establish complete history for both
  senders across all topics. No message is posted.

## Delivery

The poll interval controls how long Telegram holds an idle `getUpdates`
request open for this bot. Messages and button clicks return immediately
when available. An edit takes effect on the next poll and preserves the
cursor. Outgoing replies and retries keep their own timing.

Include `poll_interval_seconds` when creating or replacing a configuration.
Each bot's worker configuration must include this field at the top level.
If it is missing or invalid, the connector logs the reason and pauses
`getUpdates` for that bot until it reads a valid configuration.

Jarvis persists the initial receive time before the first long poll. After each
handled or ignored update the connector persists the next update offset with
Jarvis before acknowledging it to [Telegram](https://core.telegram.org/bots/api#getupdates).
Read progress belongs to the configuration and survives user deletion.
The backend verifies standalone or linked identities and authorizes inbound
messages and outbound recipients. Sender replies retain the original private
topic when present. Link codes are sent with Telegram's forwarding protection
in the same private chat and topic. Duplicate receipts do not resend codes.
Long text is split into ordered messages. A failed or uncertain send stops the
remaining parts without replay. A definitive block or deactivated recipient
is reported as unreachable. No answer is ever delivered to a group.
