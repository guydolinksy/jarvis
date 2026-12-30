# Teams connector

Experimental direct Teams Web client for multiple dedicated Microsoft 365 work
accounts in one Jarvis organization, including accounts on the same instance.
Compose starts the connector by default. Helm leaves it disabled by default.
Until an administrator saves an account, the process polls Jarvis every
15 seconds without signing in to Microsoft. It needs outbound HTTPS to login.microsoftonline.com and
teams.cloud.microsoft. The private web interfaces can change without notice.
Sign-in and messaging have not been verified against a live tenant.

## Trusted workflows

The host in `connector.py` runs one worker per configuration. It owns private
HTTP ingress, discovery, polling, session setup, cancellation and send locks.
`backend.py` supplies the private BE transport. The host imports the following
local scripts directly. Each policy lives beside the corresponding scripts.
No request or message selects executable code.

| Workflow | Execution |
| --- | --- |
| [Directory](skills/directory/SKILL.md) | Verify account and roster evidence and publish bindings |
| [Replies](skills/replies/SKILL.md) | Claim and report up to eight private jobs per reply batch |
| [Continuity](skills/continuity/SKILL.md) | Check an existing DM without sending or advancing chat progress |
| [Inbound](skills/inbound/SKILL.md) | Discover chats, forward verified events and checkpoint acknowledgments |
| [Service](skills/service/SKILL.md) | Validate direct service messages and explicit assistant sends |
| [Onboarding](skills/onboarding/SKILL.md) | Render ordered welcomes and return action binding IDs |

The local protocol modules handle OAuth and token refresh (`auth.py`),
Teams Web operations (`web.py`) and message decoding (`inbound.py`). They
receive no database client, key, backend client or routing configuration.
Compose mounts this directory at `/source` and common sources at `/shared`.
The image copies the Python modules and the complete skills tree into `/app`.

## Deployment

Build from the repository root with `docker build -f connector/teams/Dockerfile .`.
The image runs `python -B connector.py` in `/app` as UID 10001.
Run one replica. Keep ports 8000 and 8091 internal. Set the backend's `TEAMS_URL`
to the connector's HTTP origin without a path, for example `http://teams:8000`.

| Connector environment | Purpose |
| --- | --- |
| JARVIS_URL | Internal backend HTTP or HTTPS origin, without a path |
| JARVIS_CA_FILE | Optional additional backend PEM trust bundle, loaded at startup |
| CREDENTIAL_KEY | Teams-only secret for decrypting stored connector passwords |
| MONGO_URL | MongoDB connection with find-only access to jarvis.connector_credentials |
| REQUIRE_OPT_IN_CHANNELS | JSON array of native Teams group chat IDs. Defaults to `[]`. |

For example, set `REQUIRE_OPT_IN_CHANNELS='["19:example@thread.v2"]'`.
Use the exact, case-sensitive chat ID from the Teams roster, including its
suffix. Chat titles and links are not identifiers. Invalid lists stop startup.
For listed groups the connector sends `require_opt_in: true` during discovery
so new member preferences start inactive. Other groups use the normal policy.
Changing the list leaves saved preferences and direct messages unchanged.

Set `CREDENTIAL_KEY` to the random secret of at least 32 ASCII characters
in the backend's `teams` entry of `CONNECTOR_CREDENTIAL_KEYS`. Give the
connector only that entry. The key stays local and is never sent in headers.
No platform password belongs in environment variables. Restrict both listeners
to the private network because internal requests have no caller authentication.
In Jarvis administration, add a separate configuration for each account.
For each one enter the dedicated username and password.
Use an account whose sign-in name matches
its primary work email. Select the Teams Web region in the Teams admin form.
The default is `emea`. The other options are `amer` and `apac`. Saving a new
region replaces only that account's session on the next configuration refresh.
The connector rechecks the service account before resuming delivery. No
container restart is needed. Saving activates sending and receiving together.
Removing the account stops both. Authorization and individual chat preferences still apply.
Some tenants use a distinct chat routing region or a sovereign cloud. Those
deployments are outside the current routing model.

Set the inbound chat polling interval separately for each account in Jarvis
administration. Creating or replacing an account requires an explicit
`poll_interval_seconds` integer from 1 to 120. Both the scoped settings and
identity publication responses must include this field at the top level.
If it is missing or invalid, the worker logs the configuration error and
retries configuration retrieval without using a fallback polling interval.
The worker measures the interval from the end of the
previous scan and applies edits on configuration refresh without resetting
the session or chat cursors. Private reply and verification jobs keep their
own 15-second schedule. When both are due, replies run first.

## Explicit MCP sends

Only BE calls private `POST http://teams:8091/send`. The JSON body contains
exactly `user_id`, `config_id`, `channel`, `text`, `at` and `as`. Use the
verified Jarvis owner ID, exact configuration ID, existing native Teams chat
ID and an ISO 8601 timestamp with UTC offset. Personal sending (`me`) returns
501 `unsupported`.

For `assistant`, BE authorizes the owner's DM or group. The worker rechecks
the account, owner and live chat roster and reads that chat's history
immediately before posting. A newer message from anyone, including Jarvis,
returns 409 `stale`. Missing or incomplete evidence returns 424
`freshness_unavailable`. This includes unsupported nested threads, timestamps
without millisecond precision and history beyond the 50-page limit.
A confirmed send returns 200 with `message_id`. A lost or invalid receipt
returns 502 `uncertain`. Do not retry an uncertain write. The live read and
post are separate Teams operations, so another message can arrive between them.

## Sign-in and failure handling

The host calls `jarvis_common.sessions.service_credential_async` with
`teams` and the credential ID from fresh scoped settings when opening a
session. The shared resolver checks the 60-second service grant and rejects
expired or user-scoped grants. Only the resolved password goes to the login
operation. The host releases its reference after the attempt. Grant expiry
does not interrupt a signed-in session. The Teams client starts an
authorization-code flow with PKCE and the Teams Web client and callback.
It accepts ordinary Microsoft-hosted login forms or the ConvergedSignIn JSON
form description. It submits a password once per sign-in attempt. It executes
no script and imports no browser session. It requires a matching state and
a redirect to the expected Teams callback. Access and rotating refresh tokens
stay in memory. No operator app registration or bot is used.

MFA, consent, federation redirects, conditional access, stay-signed-in prompts,
unknown pages and uncertain sign-in outcomes stop the attempt. Review the
account and tenant policy before saving updated settings or restarting.
Do not weaken tenant controls. A tenant requiring interactive sign-in cannot
use this connector. Temporary backend or polling failures retain the session.
Expired or rejected refresh credentials can require operator attention.

## Configuration discovery and routing

Every 15 seconds the connector reads `GET /api/v1/internal/teams/configs` on
private backend port 8000. Each saved account provides an opaque `config_id`
(32 lowercase hexadecimal characters) and a discovery revision. New IDs
start independent workers. Existing workers pick up changes during
normal polling. Removing a configuration
retires its worker. Each worker has its own backend client, scoped grant,
Microsoft session, send lock and identity snapshot. One account requiring
interactive sign-in does not stop the others.

Workers use the routing revision from the scoped settings or identity response
for operations. All other backend calls carry `X-Jarvis-Config-Id`, including chat discovery,
inbound delivery and cursor updates. The native instance remains `teams`.
The backend supplies the same header on port 8000 for `/message` and
`/onboarding`. Port 8091 uses the body field `config_id` instead.
Missing, duplicate and unknown selections are rejected even when
only one account is configured. The header is separate from the JSON body.

## Messaging

The connector reads `/api/v1/internal/teams` and posts to its `/identities`,
`/channels`, `/inbound` and `/cursor` routes. It matches primary emails and
organizational MRIs in both directions. It polls direct and invited group chats,
checks membership again before delivery, and advances a native chat cursor after
backend acceptance or duplicate acknowledgement. Walk-in DMs supply verified
email. If the first accepted DM response includes a nonblank `walk_in_error`
of at most 4000 characters, the receiving account rechecks the peer and direct
chat membership and sends the exact text there before advancing the cursor.
Duplicates and groups never trigger this reply. Uncertain sends are not retried.
Group senders require a current directory match and backend GS approval.
Only text and HTML converted to text are forwarded. Channel posts, files and
personal ingestion are unsupported.

Each account polls `POST /api/v1/internal/teams/replies/claim` with its
configuration header and current routing `revision` in JSON. A 204 ends
the batch and a 409 triggers a settings refresh. A 200 consumes one reply.
The backend supplies only the answer or safe generation error (including HTTP
429) from the exact turn triggered by a verified connector message. Answers
generated in the LibreChat UI are never relayed.

A direct message gets a reply only in the original DM on the same account.
The worker verifies the sender’s directory binding, the live two-person roster,
the account and the revision. It rejects group targets even when a claim labels
a group as a DM. The Teams chat ID identifies the thread, so a separate non-null
thread is rejected. All replies use
plain text without mention metadata and are truncated above 24,000 UTF-8 bytes
to keep delivery to one message. Polling ignores the service account’s messages.

Group messages remain eligible for intake. Every eligible member, including
the sender, receives their own result privately. No answer goes to the group.
The backend routes each result through that member’s primary connection or,
when none exists, through all eligible onboarding connections.
A `kind: private` job carries an ID, email, optional native recipient and
plain answer. Teams checks the published binding, resolves the
email in both directions and requires any supplied MRI to match. A supplied `channel_id` pins the existing DM and forbids creating a replacement.
An unbound onboarding-route job may open a unique two-person chat. Teams
rechecks the roster and scoped settings before sending.
No group destination or onboarding formatting is used.

Credential rotation replaces the session without resetting backend chat cursors
or primary selection. Saving an edit does not wake the worker, validate against Teams, send a test
message or initiate a continuity check. Normal polling continues. On the next
message, the backend can issue a `kind: verify` claim to check the existing DM
without creating a chat or sending a message. Teams normally requires
the original chat ID, the current service account and the exact peer in a
unique direct roster, plus the published and live email binding. When supplied,
the saved message ID must identify a message authored by that peer in the DM.
This read never advances a cursor or resubmits messages. A missing chat in a
complete roster reports `unreachable`. Filtered or conflicting evidence, missing
message history and changed settings report `unknown` and cannot authorize
a transfer or fallback. A verified existing DM reports `success`. For legacy
claims with `channel_id: null`, Teams looks up a unique existing DM by verified
peer and email and returns its `channel_id` on success for backend digest
comparison. Multiple candidates or incomplete evidence return `unknown`.

Direct replies, private deliveries and verification jobs report `revision` and `status` to
`POST /api/v1/internal/teams/replies/{id}/result` with the same configuration
header. Confirmed submissions report `success`. Only a definitively
missing DM on a direct reply, pinned private delivery or verification reports
`status: unreachable` with `reason: chat_not_found`. This lets the backend
clear the affected primary and consider default DMs on the same service.
Pinned delivery never opens a replacement DM. Other definitive failures,
including missing or blocked recipients, report `unreachable` without a reason
so the backend excludes that destination. A deleted source message, generic 404, timeout, ambiguous
identity or uncertain write reports `unknown`. The connector never retries a
claimed send or lost callback.

## Service-account sends

On private port 8000, send an `application/json` object with exactly one
`X-Jarvis-Config-Id` header and no Origin header. Both routes require a unique
Teams work email match, reject the service account itself, resolve or create a
unique direct chat and recheck its two members.

- `POST /message` takes `recipient`, `text` and an optional `thread` string.
  The thread cannot override routing.
- `POST /onboarding` takes `email`, `text`, `instance`, `account`, `skills` and
  an optional `skill_urls` array.
  It additionally checks the directory, instance and service account.

Invitations take the raw cohort message in `text` and a required ordered array
of `{"name": "...", "message": "..."}` objects in `skills`. Teams sends one
DM with the cohort message followed by one `name - message` line per skill
in the supplied order. When BE supplies `skill_urls`, each skill name links
to the Jarvis confirmation page at the same array position. The connector
preserves the full `/#onboarding_action=<token>` fragment on the public
Jarvis URL. The 76-character URL-safe token stays out of the browser's
initial HTTP request to Jarvis. Teams rejects
an array of the wrong length or an invalid destination before opening a DM.
Opening or previewing the link takes no action. The intended owner signs in
to Jarvis and confirms within 24 hours to submit the skill name once as a
private reply. Jarvis handles confirmation and expiry.

Skill names with action links and authored Markdown links in skill messages
use Teams `RichText/Html`. For example,
`[Connect](http://localhost:8080/?platform=mattermost#connections)` makes
**Connect** clickable independently of the skill name.
Only absolute HTTP and HTTPS links without embedded credentials are converted.
The connector escapes labels, URLs and all other text, including the cohort
message and skill names. It adds no mention metadata. Welcomes without valid
skill links and ordinary messages use plain text. Generated URLs never appear
in plain text. There is no fallback resend.
Pass `[]` for a message alone or empty text for skills alone.
Blank text with no skills fails before opening a chat.

Both routes return HTTP 200 with a JSON `status` field. A value of
`success` means Teams accepted the submission. Delivery is not guaranteed.
For a successful invitation with nonempty `skill_urls`, the response also
includes `recipient` (verified Teams peer ID), `channel_id` (the two-person
chat ID) and `message_id` (the welcome post ID from Teams). BE uses these
identifiers to bind the actions to the original DM. Other responses contain
only `status`.
`failure` indicates a rejected request or a failure before submission.
`unconfirmed` means the submission outcome is unknown. Do not retry an
unconfirmed send or a request whose response was lost.

## Protocol references

[Teams Web request examples](https://github.com/nakasyou/teams-api/tree/main/src/rest/routes)
cover profile lookup, roster retrieval, history, chat creation and posting.
[Web authorization parameters](https://github.com/nakasyou/teams-api/blob/main/src/auth/estsAuth.ts)
and the [community sign-in protocol description](https://github.com/himmelblau-idm/ests_spec/blob/main/ests-spec.md)
inform the HTTP flow. These sources do not establish that a given tenant will
accept an unattended sign-in.
