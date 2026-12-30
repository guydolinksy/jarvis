# Jarvis management console

The console uses React, TanStack Query, strict TypeScript and Ant Design. The browser entry point is `index.html`, with components in `src/` and public branding in `public/branding/`. Use `fe/` as the Docker build context.

## Local development through nginx

Start the project with the existing Compose launcher (`./local/start.sh` or **Jarvis Docker**). After migrating from the static client, rebuild once with that launcher so the FE container runs the Dockerfile’s `development` target. Open the existing gateway at `http://localhost:8080/` or the configured browser origin.

Compose mounts `src/`, `index.html`, `vite.config.ts` and `public/branding/` read-only under `/app`. Vite polls these paths to pick up Docker Desktop edits. The React plugin provides Fast Refresh for component edits. Changes to HTML or static assets can reload the page. The browser connects to `/__vite_hmr` on the same origin. The gateway forwards the host and WebSocket upgrade to `fe:8080`. No separate Vite port is exposed. `VITE_ALLOWED_HOST` is the public development hostname without scheme or port. Keep secrets out of Vite variables and public files.

Whenever you add an FE dependency, rebuild the development image yourself without waiting for a separate user request. From the repository root, run `docker build --target development -t jarvis-fe:local ./fe`. Also rebuild after other dependency changes or edits to the Dockerfile. Compose mounts Vite configuration directly. If refresh stops, check that the development target is selected, the mounts match the current checkout and the browser’s WebSocket request to `/__vite_hmr` receives HTTP 101.

## Production

The Docker build stage installs dependencies with Node 22 and runs `npm run build` to type-check and bundle the app with Vite. The final `production` stage copies only the built `dist/` assets into nginx. Ant Design generates styles at runtime, so the nginx content security policy permits inline styles while keeping scripts same-origin. Production needs no Node runtime, HMR proxy or frontend credentials. Nginx runs on port 8080 as UID/GID 101 with a read-only root and writable `/tmp`. GET /healthz checks static serving. Replicas are stateless.

In Kubernetes, the ingress terminates public HTTPS. Route `/` to the frontend Service and `/api` to the backend Service on the same public host. The ingress forwards requests over private HTTP by default. Nginx listens on HTTP port 8080, including `/healthz`, without a service certificate or a TLS switch. Keep these Services private and restrict access through the deployment network policies.

Helm and Compose own deployment addresses. The static frontend makes no server-to-server calls and needs no internal DNS names or trust list. Browser requests use same-origin credentials under `/api/v1/` and `/api/alfred/`. The Jarvis session cookie covers both paths. Keep session cookies HttpOnly and use Secure on HTTPS. Preserve the original browser Origin and configure the backend with the exact public origin, including its scheme and port. Register the URL ending in /api/v1/auth/callback with the identity provider. OIDC is configured exclusively at deployment. LibreChat owns agent and MCP settings.

The Compose gateway serves Jarvis at `/`, the backend at `/api` and LibreChat at `/chat`.

An administrator selects the Mattermost site in Overview → Connectors. Onboarding links use the configured LibreChat origin and path prefix, ending in `/c/<conversation-id>`. Both web schemes are accepted without an HTTP host list or extra opt-in. Links containing embedded credentials are rejected. The frontend never rewrites a configured scheme or disables certificate verification.

HTTP leaves traffic unencrypted. Use verified HTTPS when credentials or messages traverse untrusted networks. Identity providers can impose their own issuer and callback rules. Browser secure-context restrictions may limit clipboard access over HTTP.

Local Compose provides an LDAP-backed OIDC issuer for Jarvis and LibreChat. Helm installations must supply the issuer explicitly through deployment values or a configured Secret. The console has no provider default or provider-specific logic. Request `openid profile email groups` and use the same issuer URL for browser and server discovery.

The browser loads GET /api/v1/me using the session cookie. A missing or expired session automatically starts OIDC through GET /api/v1/auth/login. The browser redirects to the configured sign-in provider and returns to Jarvis after authentication. Only recognized connection platforms are forwarded. The browser stores a timestamp in sessionStorage to limit automatic redirects to one per tab per five minutes. Repeated failures or blocked storage show a manual retry. Explicit sign-out uses POST /api/v1/auth/logout and waits for a reload before starting another session. Routes below are relative to /api/v1 unless a full /api/ path is shown.

| Screen | Access | Backend calls |
| --- | --- | --- |
| #overview | Administrator | GET /overview/users, /discovery and /analytics, GET/POST /cohorts, PUT/DELETE /cohorts/{id}, GET/PUT /admin/walk-in-error, GET/POST /admin/resources and PUT/DELETE /admin/resources/{id} for skills, POST /onboarding/direct and /onboarding/again, DELETE /overview/users/{uid}, GET /settings/connectors, GET/POST /settings/{platform}, PUT/PATCH/DELETE /settings/{platform}/{config_id}, POST /settings/mattermost/verify and /settings/graph/{config_id}/authorize |
| #search | Signed in | POST /search |
| #calendar | Signed in, owner only | GET /calendar/events with start, end and optional cursor |
| #library | Signed in | GET /resources and /resources/{id}, POST /resources/{id}/pull, GET /copies and /copies/{id} |
| #catalog | Administrator | GET and POST /admin/resources, PUT and DELETE /admin/resources/{id} |
| #connections | Signed in | POST /api/alfred/preview and /api/alfred/register, GET /api/alfred/devices, DELETE /api/alfred/devices/{id}, GET and POST /settings/telegram/links, POST /settings/telegram/links/confirm, GET /platforms and /onboarding, PUT and DELETE /platforms/{platform}, POST /platforms/mattermost/token and /platforms/mattermost/mine, POST /platforms/graph/{config_id}/authorize, PUT and DELETE /platforms/graph/{config_id}, POST and DELETE /alfred/jabber/token, GET/POST/DELETE /alfred/outlook/token |
| #restrictions | Signed in | GET and PUT /settings/restrictions, GET /settings/primary-connection and /settings/chats for suggestions |
| #settings | Signed in | GET /settings, PUT /settings/prompt and PUT /settings/litellm, GET and PUT /settings/chats, PUT /settings/chats/policy |

The backend enforces roles and document access. The UI displays only configured flags for existing credentials. The Mattermost setup wizard holds a verified token in memory until save or cancellation. Other key and credential inputs are cleared on submission, including on failure. The browser does not persist credentials in application storage or display raw API error bodies. Only allowlisted connector diagnostics are shown for configuration errors. Search results and provenance are rendered as text.

## Site branding

The frontend serves three public files under `/branding/`. Override individual files in `/srv/jarvis/branding/` at deployment. Keep the other bundled files in place. No rebuild is needed.

- `site.json` contains one field and defaults to `{"name":"Assistant"}`. Set `{"name":"Jarvis"}` or `{"name":"Donna"}` and reload. The initial HTML title is Assistant. Once loaded, the console shows the site name alone before sign-in and appends it to each signed-in page title, for example `Calendar | Donna`. A missing, blank or non-string name or an unreadable file leaves Assistant as the default.
- Helm uses `branding.name` for this file, the Chat title (for example `Chat | Donna`), installed app name and backend `SITE_NAME`. Navigation, the Slack app and bot manifest, Mattermost consent and private chat invitations use the same name. Existing Slack apps keep their saved names.
- `logo.svg` is the navigation image, displayed at 34 × 34 pixels on a dark background.
- `favicon.svg` is the browser icon.

Use trusted, self-contained SVG images and public display strings only. The console loads these files from the same origin without delaying sign-in. Reload the page after changing the files.

## Overview dashboard

Overview actions use icons with short tooltips. Click a connector, skill or cohort row to edit it. Drag the cohort handle or use Move Up and Move Down to reorder without opening the editor. Times from the past 30 days appear as relative times. Older timestamps show the local date. Hover or focus for the exact local date and time.

Connectors, Skills, Cohorts, Users and Ingestion expand independently. Connectors, Skills and Cohorts show configured totals and open initially when their respective count is zero. Users and Ingestion start collapsed. The section headers provide shortcuts to Onboard user, Add cohort, Add skill and Add connector even while collapsed. Counters load immediately. Select a user counter to expand the table and filter it. Add cohort searches available LDAP groups by name or ID. You can also enter an ID before the first sync. Ingestion shows indexed and pending records, accepted submissions, duplicates and searches. Expand Ingestion for queue details and a link to search. TanStack Query polls active data views every 30 seconds while the tab is visible and refetches stale data on focus or reconnect. Each section shows the last successful fetch time inline. For multiple data sources this is the oldest successful timestamp across the section. Search runs only on submission. Writes are never polled or automatically retried.

### Users

Search narrows the population before the server counts users. Choose Total, Active (message received in the last seven days), Inactive (last message older than seven days), Invited (at least one successful send), Initiated (awaiting a result with no successes), Failed (all attempted connectors reported failure), Pending (null user status) or Walk-in (contacted Jarvis without a configured group). Walk-ins can overlap other categories. Select any Users counter to filter the results. Select the active counter again to return to Total. Total always shows all users matching the search. Each selection preserves the search, returns to page one and clears the selected rows. Pending shows `counts.no_invitation` and applies `filter=no_invitation`. The Users table shows each connector name with a blue clock for initiated, a green check for success or a red cross for failure. Hover or focus to see the status, relative update time and local timestamp. Connector names in Users are read-only. Each `invitation_status[config_id]` entry supplies its current `name`, `platform`, `status` and `updated_at`. A null status means no invitation attempt. An empty connector set never counts as failure. Initiated has no timeout. A verified incoming message takes precedence over invitation outcomes for the user’s status. GET /overview/users takes `q`, `filter`, `offset` and `limit=50`. Search, filter and page changes clear the current page selection. Status includes relative time since `last_activity_at` when available, for example “Active 5 minutes ago”. Hover, focus or tap the time for the exact local date and time. Only a verified inbound message counts for its sender. Console sign-ins, outbound messages and other group members’ messages do not count.

Use the message button on a row to onboard one user again. The button stays visible on touch devices. Select several rows for the floating **Onboard again** action. After confirmation, the browser sends the selected IDs once as `user_ids` to POST /onboarding/again and displays each result. The backend uses the same cohort selection rules as automatic onboarding. When a repeat is queued, prior activity status resets and personal settings stay unchanged. Each configured service account attempts delivery. The console refreshes user statuses and counts after the request. Successful delivery shows Invited until fresh inbound activity. A queued result does not confirm delivery.

### Permanent user deletion

In Overview, select users and choose **Delete user** or **Delete users** in the floating bar. The row trash button still targets just that row. Review the names and IDs, type `DELETE` for one account or the displayed phrase including the count (for example, `DELETE 3`) for several, then choose **Delete permanently**. Cancel or Escape sends nothing. Selecting your own account disables deletion for the entire selection.

The console sends separate requests in sequence, one per account, and reports individual outcomes. Leaving Overview interrupts the batch. Each request uses `DELETE /overview/users/{uid}` with JSON `{"confirm":"<uid>"}`. The backend authorizes the administrator and rejects self-deletion. The console reports success only when Jarvis finishes cleanup and returns HTTP 200 with `{"status":"deleted"}`. The console never retries automatically. Check the account status if the response is uncertain.

Jarvis removes sessions, personal credentials, jobs, search records and its stored LibreChat IDs and mappings. LibreChat accounts, conversations and files remain untouched. Other users’ data, shared records and external LDAP, messaging and LiteLLM accounts remain intact.

### First enrollment

Users → Onboard user lists current LDAP users awaiting first enrollment. The picker displays the directory label and opaque user ID to distinguish duplicate names. Select the cohort to copy alongside the user returned by discovery. Use the Users table for repeat onboarding.

## Restrictions

Add, edit or remove category, connection and channel rows. Describe which outgoing messages each category covers. Pick a platform and exact connection ID, then a channel ID within that connection. Suggestions come from your connections and chats. Manual IDs are unverified. Configuration IDs require 32 lowercase hexadecimal characters. Channel IDs accept 1–512 characters without surrounding whitespace, line breaks or null characters. Category names and descriptions allow 1–160 and 1–4,000 characters respectively after trimming. Changing a platform clears the connection and channel. Changing a connection clears the channel.

The console displays the rules returned by `GET /settings/restrictions`. If you have no saved settings, the list is empty. Opening the tab creates no rules.

Only the onboarding skill supplies **clear intent** as the first editable category, limited to trusted private chats. It calls the owner-scoped Jarvis MCP tool `restrictions_initialize({rules:[...]})`, which returns `{created:boolean}`. Initialization creates settings only when absent. It preserves your edits and any deliberately saved empty list.

Each row has a **Trusted private only** checkbox. When checked, the rule applies only to a request from a trusted private chat. Message context can help identify intent but cannot establish trust. Manually added rows and saved rows without `trusted_private_only` start unchecked.

**Send as Me** and **Send as 🧞** are independent and start at **Ask** for manually added rows. The most specific matching scope wins, in order of channel, connection, then category. Within that scope, the strictest choice wins. **Drop** blocks the message. **Ask** blocks the proposed send and forwards one private approval request to your verified primary DM. **Allow** permits sending only after authorization and a check for newer messages at the destination.

If the request originated in your verified primary DM, Jarvis skips forwarding. If that chat is missing or unreachable, Jarvis drops the request without trying another route. A queued request does not confirm delivery.

The native LibreChat skill **Approval Replies** interprets your reply in your verified primary DM. If you clearly approve one identifiable proposal, the skill reissues it once with the same sender, configuration, destination, text and original `at` timestamp. Jarvis rechecks current authorization, Restrictions and freshness. A newer message at the destination blocks the send. Another **Ask** stops the attempt. A refusal, an ambiguous reply or a requested edit does not authorize the original proposal.

Choose **Save restrictions** to save up to 200 rules to your account. Removing every rule and saving clears the list. GET and PUT use `{"rules":[...]}` with lowercase `me` and `assistant` decisions, the boolean `trusted_private_only` and the fields for each scope. The server determines the owner. Unsaved edits survive console navigation in this tab until reload, tab closure or sign-out. Failed saves leave edits available. Jarvis checks the saved rules on each `send_message` call.

## Calendar

Open **Calendar** and select a date to see your events. Use the month picker, arrows or **Today** to move between dates. Counts include every event overlapping each local day. The agenda marks all-day, recurring and private events. Expand an event to see its full dates and local times, original time zone, source, calendar and event IDs, location, description, series and sync details. **Meeting details** shows supplied importance, sensitivity, availability, recurrence, organizer, invitees and their roles and responses, your response, reminders, categories and online meeting information. The viewer recognizes these properties directly on the event or inside Outlook flags. **Additional Outlook properties** keeps unknown names and conflicting values visible. Boolean values appear as Yes or No and numeric zero remains visible. The tab is read-only. An empty day means no events were returned for that day.

The browser requests the visible six weeks from GET /calendar/events using ISO timestamps for the inclusive start and exclusive end. It follows each `next_cursor` with the same range and a `cursor` parameter. The server determines the owner from the session. Each day runs from local midnight to the next local midnight, including daylight-saving transitions. Events ending exactly at midnight appear only through the preceding day.

Calendar displays only stored events whose start precedes the range end and whose end follows the range start. An event spanning several days appears on each overlapping local date. Recurrence rules and exceptions appear as supplied in the event details. The viewer generates no occurrences.

## Resources

Open **Resources → Available** to search by name, native skill name, description or type. Preview loads the current original. **My copies** lists your own native LibreChat skills, including skills created outside Jarvis, plus your saved agents and prompt templates. Use **Refresh** to check for changes.

The catalog compares skills by canonical native name, such as `jarvis-calendar` for Calendar. **Add to LibreChat** installs a missing skill. **Pull update** requires confirmation before replacing a different personal version. Current skills need no action. A name conflict or unavailable comparison prevents updates. Skill pulls send the reviewed catalog `checksum` and personal `local_checksum` (null for a missing skill). If either version changed, refresh and review again. No update runs automatically from this screen.

For agents and prompt templates, **Save to My copies** sends a bodyless POST. The first pull saves a snapshot in Jarvis. A repeat returns the same unchanged copy. These copies persist after a source changes, disappears or becomes inaccessible.

The backend verifies the signed-in subject and current OIDC UserInfo groups independently for every catalog list, preview and pull, including direct IDs. The browser sends no membership assertions and stores no group list. Search and type filters operate only on returned resources. The same-origin HttpOnly credential cookie (Secure on HTTPS) is scoped to /api/v1/resources. If the catalog credential expires, the console checks GET /me. A valid Jarvis session keeps My copies available and shows a sign-in link to renew catalog access. An expired Jarvis session returns to normal sign-in. If access cannot be verified, the console clears catalog results. Personal copies use the Jarvis session independently.

Administrators manage skills in **Overview → Skills**, immediately above Cohorts. The badge counts configured skills. Select **Add skill** and enter a name, optional description and `SKILL.md` content. The editor and imports allow up to 128 UTF-16 units for the title, 1,024 for the description and 100,000 for the body. The preview shows the lowercase, hyphenated LibreChat name. Rename reserved commands and names starting with `claude-` or `anthropic-`. The server generates an identifier when a title contains no usable ASCII letters or digits. Keep derived names within 64 characters. Choose 1–100 distinct entries in **Allowed groups**. Search by directory name or ID. To add a group before sync, type the ID and choose **Add exact LDAP ID**. Expand the group count to review assignments. Select **Edit** to change or remove the skill.

Select a mode for each allowed group, including **Default**. Expand the skill’s group count to review the saved modes.

| Mode | JSON value | What users receive |
| --- | --- | --- |
| Available in UI (default) | `pull` | Users can save the skill themselves. Onboarding takes no action. |
| Auto install | `push` | Onboarding silently adds a missing personal skill to LibreChat. |
| Highlight in onboarding | `option` | Onboarding installs the personal skill before the welcome and highlights it in the welcome with a required, nonblank message. |
| Auto use | `always` | Installs silently and enables LibreChat’s native `alwaysApply` for the personal skill. |

Automatic installation preserves personal edits. Clicking an onboarding button, confirming a link or typing a reply does not install a skill.

Only **Highlight in onboarding** enables the message editor. Switching modes preserves the text. Removing and reselecting a group during the same edit restores its draft settings. You can save settings before adding a group to a cohort. The warning icon explains when onboarding actions have no effect. Removing a group from all cohorts preserves its settings.

On **Default**, **Auto install**, **Highlight in onboarding** and **Auto use** apply to all users at onboarding, including directory users. They use the Default cohort’s priority or rank last when no such cohort exists. **Available in UI** on Default alone stays limited to eligible walk-ins with a Default cohort. Default uses `group_id: null`, distinct from an LDAP group named Default. It does not enroll users or grant LDAP membership, other group skills, agents or templates.

For each skill, the lowest numeric priority wins across matching configured directory groups and eligible Default rules. A winning pull rule suppresses lower-priority installations and highlights. Equal priorities have no defined winner. Highlighted skills appear in priority order.

Choose **Export JSON** or **Export JSONL** beside a skill to download one skill object containing `kind` (always `skill`), `name`, `description`, `body` and `groups`. The optional `native_name` fixes the LibreChat identifier independently of the display name. For example, a skill titled Storage can keep `jarvis-storage` through import, title edits and export. Use 1–64 lowercase ASCII letters or digits with single hyphens between words. Reserved names and prefixes still apply. Omit this field to derive the identifier from the title. Each group includes `group_id`, `mode` and `onboarding_message`, including retained text for pull, push and always rows. The file omits the resource ID and server metadata.

Choose **Import skill** beside **Add skill** and select one or more JSON or JSONL files. Each nonblank JSONL line contains one skill object. The browser validates each entry locally and identifies errors by file and line. One valid entry opens an editable **New skill** draft. Review it and choose **Save** to create a new skill. Selecting several entries opens a review with each validation result. Expand a valid entry to inspect its content, groups and modes. **Import ready skills** sends each ready entry once to POST /admin/resources. Existing skills stay unchanged.

Imports preserve all directory rules and any explicit Default, including pull. If Default is absent, the draft copies an Auto install, Highlight in onboarding or Auto use rule and its message to Default. When those settings differ, choose which rule applies to all users before saving. Batch entries awaiting a choice stay out of the ready list. Pull-only files stay unchanged. If adding Default would exceed 100 groups, the file needs revision before import.

The batch review reports each result. Invalid entries stay out of the import. A rejected entry shows its error. An unconfirmed request may have saved a skill, so check the Skills list before selecting that entry again. If importing stops early, the button sends only remaining ready entries. Closing the review leaves successful imports in place.

Manage resources remains the administrator screen for agents and prompt templates. Create hidden drafts, publish to any of 1–100 exact audience group IDs, edit or remove an original. Audience IDs are resource access rules. They never identify which groups the current user belongs to. The regular library always uses the same filtered endpoints, including for administrators. Skill descriptions, bodies and onboarding messages support inline Markdown links to root-relative paths, HTTPS addresses and same-origin HTTP addresses. Library responses can expand setup links to the local Jarvis origin. Editing preserves Markdown source and previews the links. HTML and unsupported links stay plain text.

## Personal settings

GET /settings returns the personal override `system_prompt`, copied default `onboarding_system_prompt` and `litellm_key_configured` flag. Settings shows the effective prompt and its source. Edit starts with that text. Saving an unchanged default creates no override. Background refreshes preserve drafts, and Cancel shows the latest saved value. Save instructions independently with PUT /settings/prompt and a JSON object containing system_prompt (up to 16,000 characters). A successful update returns 204. Saving an empty or whitespace-only prompt restores the copied onboarding default. The backend stores the personal prompt encrypted in MongoDB.

Each new channel conversation starts with fresh history under its verified LibreChat owner. It uses the owner's personal instructions when present, otherwise the copied onboarding default. Required safety instructions remain in effect. Existing conversations and the original cohort prompt are unchanged.

Settings displays a fixed mask for a saved LiteLLM key. Edit opens an empty replacement field. Save submits the new key, and Cancel clears the draft without making a request. PUT /settings/litellm accepts api_key separately. A successful save confirms storage in Jarvis. GET /settings reports litellm_status separately because synchronization to the owner's LibreChat account can be pending or blocked. Provider confirmation indicates credential presence only. The browser never receives a saved key, supplies a model request override or embeds a key in a conversation. No proxy token or LiteLLM deployment secret is needed in the frontend.

### LibreChat authorization

Settings uses the Jarvis session and the same-origin API. The backend authorizes each credential or chat operation and calls `POST /v1/token` on standalone Jibre. Jibre resolves the LibreChat account in MongoDB and returns a native LibreChat JWT that the backend can reuse for 60 seconds to call the private LibreChat API directly. LibreChat runs unchanged, with no injected code. Keep these internal endpoints off the public ingress. The browser receives no service tokens or signing material.

## Cohorts and messaging connections

In **Overview → Cohorts**, select **Add cohort**. Choose one or more groups by name or ID. Before sync, enter an ID and choose **Add exact LDAP ID**. **Default (walk-ins only)** welcomes an unenrolled walk-in on their next verified direct message. Adding Default alone does not enroll or message waiting users. Automatic LDAP onboarding requires a matching configured group. New group-specific cohorts appear above Default.

Drag a row or use the arrows to change the order. Changes save automatically. Jarvis uses the matching cohort with the lowest priority number. Choose **Edit** to change the prompt, onboarding message and suggested connections or remove a cohort. On every platform, invitations show the cohort message followed by highlighted skill names and messages. Jarvis does not append a sign-in URL or suggested connections. Mattermost uses bullets and buttons. Telegram and Slack offer one button per selected skill. Teams, Jabber and HTML email link each highlighted skill name where supported. Defaults are copied once and grant no permissions.

When no cohort includes Default, edit **Walk-in reply** directly above the cohort list. Save a custom reply of up to 4,000 characters or clear the input and select **Restore default**.

GET and PUT `/admin/walk-in-error` return `message` (the saved override, empty when unset) and `default_message` (the editor placeholder). PUT accepts only `{"message":"..."}`. A missing, empty or whitespace-only override uses “We couldn’t onboard you automatically. Please contact your administrator for access.”

Only verified, unenrolled walk-ins who match no cohort receive the active reply, once per incoming direct message through the same connector account and channel. Jarvis skips LibreChat processing for answered messages. A missing override never causes a message to be queued. Account binding and activity checks still apply, and the sender remains eligible for later onboarding.

`GET /cohorts` lists cohorts. Create with `POST /cohorts` and edit or remove with `PUT` or `DELETE /cohorts/{id}`. Reordering uses the existing cohort update endpoint. The server generates the cohort ID. `GET /discovery` supplies directory suggestions and eligible users. For manual enrollment, Users → Onboard user submits `uid` and the selected `cohort_id` to `POST /onboarding/direct`.

### Responding to a highlighted skill

Open the linked skill name in Teams, Jabber or HTML email and sign in as the invitation recipient. The `/#onboarding_action=<token>` fragment stays out of the page request and server access logs. Jarvis removes it from the address bar and keeps the token in tab storage through sign-in. If tab storage is blocked, reopen the original link after signing in. The console previews the offer with `POST /onboarding/actions/preview`. Opening or cancelling leaves the link unused. Only explicit confirmation calls `POST /onboarding/actions/confirm`. Both requests send only `{token}`. Each link is valid once for 24 hours. Confirmation submits `Onboard skill <name>` to the original private chat on Teams or Jabber, or to LibreChat for email. Jarvis returns the completed answer in the invitation email thread. Email confirmation also shows the authored setup instructions and a link to Resources filtered by skill name. Typed replies keep their original text.

### Connection links

Signed-in users open **My connections** or follow a skill link. The requested setup appears first after login. Use `[Connect email](/?platform=email)`, `[Connect Mattermost](/?platform=mattermost)` or `[Connect Outlook](/?platform=outlook)`. Opening a link does not grant access. Only a recognized platform name is forwarded during SSO. GET /onboarding provides chat links. GET /platforms provides authorized account settings and job status. Background updates keep connection status current without resetting an unchanged form.

For Slack and Mattermost, PUT /platforms/{platform} sends configuration and credentials directly to Jarvis over the current browser origin. For Slack, choose a configured workspace and service account, then enter your Slack user ID, channel IDs and user OAuth token. Choose **Connect and sync** to start ongoing sync of the selected channels. The Slack card shows sync status automatically. When several Slack services share your workspace, select one by connector name, bot member ID and configuration ID. This determines which service’s sync interval applies. The selected `config_id` travels with the workspace ID. Every grant requires an explicit `config_id`, even if the workspace has only one service. Missing or malformed saved IDs produce a contract error. Jarvis never infers a service from the workspace. For Mattermost, select the site and service account listed in `GET /platforms` under `sites`. The console sends the selected `config_id` alongside `channel_ids` in `config`. It never picks the first server or account. Changing the selection clears the draft token and channel IDs. Saving replaces the user’s single Mattermost import binding. Mining uses the saved binding. Secrets are never populated from GET responses or sent to LibreChat. For manual Mattermost tokens, POST /platforms/mattermost/mine queues a pull. DELETE /platforms/{platform} disconnects the account. For Slack, choose **Revoke access** in Jarvis and revoke the OAuth token separately in Slack.

**Mattermost** also offers **Generate a token and sync**. The onboarding link preselects this option for an unconfigured account. Consent starts unchecked and the manual token option remains available. Select a site, enter the channel IDs, your Mattermost login, password and any required MFA code. Review the site and authorize token creation and continuous sync. POST /platforms/mattermost/token uses a temporary login and checks the account email. Jarvis stores the generated token encrypted and ends the temporary session. **Revoke access** stops syncing and requests removal of the generated token from Mattermost where possible. Revoke manually supplied tokens directly in Mattermost. If the site changes, review the current site and channels before reconnecting. The saved connection remains revocable even if the site is unavailable.

**Microsoft Graph** shows a separate card for each service. Check its name and configuration ID, choose **Connect with Microsoft** and sign in with your own account. **Allow send from my mailbox** starts off. To enable it later, check the box and choose **Authorize sending** to consent through Microsoft. To stop sending while retaining mail sync, uncheck it and choose **Disable sending**. **Disconnect** removes access through that service only. Calendar access is separate.

The personal authorization request sends only `allow_send` to `POST /platforms/graph/{config_id}/authorize`. The signed-in session identifies the owner. Disabling sends uses `PUT /platforms/graph/{config_id}` with `{"allow_send":false}`. Disconnect uses DELETE on the same path.

**Email** shows one card per administrator-defined service and keeps stale saved connections available for revocation. Check the service name, exact configuration ID and signed-in address on each card. Both IMAP and SMTP use that address. Only administrators set the hosts and ports. Create an app password with the provider and choose **Connect and sync email** to sync current and future Inbox messages. **Sync now** queues an individual Inbox sync using the saved connection.

**Allow send** starts off for each connection. Enabling it authorizes sending from that mailbox. Turning it off keeps Inbox sync active. **Use IMAP password for SMTP** starts on. Turn it off to enter a separate SMTP password. Turning it back on and saving removes the override. For unchanged connections, leave the password fields blank to retain saved values. New connections and reconnects require the IMAP password and any separate SMTP password. Adding a new SMTP override also requires that password.

GET /platforms returns one email row per configuration, with status, connector name and nonsecret settings. PUT /platforms/email sends only `config` with `config_id`, `allow_send` and `smtp_inherit`, plus `credentials` containing only newly supplied `password` and optional `smtp_password`. Passwords are cleared on submission and stay out of the query cache. POST /platforms/email/mine?config_id=… and DELETE /platforms/email?config_id=… target one configuration. Neither operation sends credentials. **Revoke access** stops sync and sending for that connection. Revoke app passwords separately at the provider if needed.

**Outlook via Alfred** uses an upload-only token separate from Jabber. Create, replace or revoke it under **My connections**. GET /alfred/outlook/token shows its configured state. After enrollment, POST reveals the new token once. DELETE revokes it. Configure the local importer with the Jarvis address and token, then choose local data to upload.

All environments require exact membership in the configured OIDC administrator group. Manage membership in LDAP and configure the OIDC issuer to include the administrator group in the standard `groups` claim. The backend denies administrator privileges for missing or invalid group claims. The frontend shows administrator controls only when `GET /api/v1/me` returns the boolean `admin: true`. The browser displays the profile email and leaves matching to the backend.

Sign-in uses the authenticated OIDC `email` after trimming and case folding. It requires no LDAP lookup, sync record or cohort. Connector accounts require an unambiguous match within the organization. No email verification flag or custom claim is required. **Self-assigned addresses can allow impersonation. Self-assigned groups can grant unauthorized access, including administrator privileges.** Restrict group assignment to trusted administrators or directory synchronization. Restrict email assignment to trusted administrators or authoritative directory synchronization on the identity provider and each messaging service.

The internal user ID is derived from the organization and normalized email. The normalized email is stored encrypted. Jarvis retains no immutable LDAP user ID. A change to the normalized address creates a new identity. **Reusing an address can expose the previous owner’s data** because the same address in the same organization produces the same user ID. Avoid recycling addresses and never transfer existing account bindings automatically.

OIDC subjects and native connector IDs are used for authentication and binding checks. When changing issuers, update both clients, check callback URLs and require fresh sign-in. LibreChat grants retain the actual owner and OpenID identifiers.

## Alfred devices

### Manual pairing

1. Open **My connections → Alfred devices** and check the account shown under **Pair with a code**.
2. Choose **Generate pairing code**. Enter the five groups of four characters in Alfred on your own device. Keep the code private. It works once within ten minutes. **Replace code** invalidates the previous code across all tabs.
3. After Alfred confirms pairing, select **Refresh devices** to hide the code and check the registered device. Use **Revoke access** for an unexpected device.

**Hide code** removes the code from view. Leaving My connections also clears the display. Neither cancels an unused code. **Cancel unused code** invalidates the latest outstanding code even after a reload. It leaves registered devices intact. The countdown shows time until expiry and cannot detect redemption or replacement in another session.

The signed-in console rechecks the account before issuing or cancelling a code. It sends `POST /api/alfred/codes` with `{}` to generate or replace a code and `DELETE /api/alfred/codes` to cancel. The code stays in component memory only, outside the query cache, browser storage, URLs and logs.

### Browser pairing

Open **My connections → Alfred devices** to download the client for Windows, macOS or Linux. Start browser pairing in Alfred. Sign in if prompted. Check the proposed device name and your account email, then choose **Register device** only if you initiated the request. The name is supplied by the device. **Cancel** discards the local request. Unconfirmed requests expire after ten minutes. **Revoke access** removes one registration. Alfred learns of revocation on its next request.

The browser captures a single `alfred_state` in tab-scoped session storage, immediately replaces the URL with `/#connections` and restores the pending request after OIDC. The state goes in POST bodies for `/api/alfred/preview` and `/api/alfred/register`. Keep query strings and request bodies out of gateway logs. Preview cannot activate a device. Registration needs explicit confirmation and is never replayed automatically. The desktop credential stays on the device. Review the signed-in owner's registrations with GET `/api/alfred/devices` and revoke with DELETE `/api/alfred/devices/{id}`. Pairing is independent of standalone importer tokens and does not start a transfer.

### Credentials and downloads

Alfred handles code redemption and credential renewal in the desktop client. Device credentials last 90 days and renew automatically after 60 days. Existing credentials remain valid until their first rotation, which is due immediately. Renewal preserves the device ID and grants. Personal upload tokens and route tokens remain separate.

Only Compose mounts the repository-root `dist/` directory read-only at `/app/public/static` in FE. Helm mounts a separate persistent volume read-only at `/srv/jarvis/static`. Both serve downloads under `/static/`. Publish versioned installers in the mount’s `alfred/` directory and preserve the relative symlinks for `Alfred-Setup.exe`, `Alfred.dmg` and `alfred-linux`. Stable and versioned paths download as attachments. Missing files return 404. The FE image contains its compiled web application and excludes the download directory.

## Jabber

Onboarded LDAP users can import Jabber data through Alfred. My connections reads the Jabber entry in GET /platforms for entitlement and upload token status. POST /alfred/jabber/token creates or replaces an upload-only token. Copy it into Alfred before hiding it, refreshing or leaving the screen. DELETE /alfred/jabber/token revokes it. Jarvis never asks for a personal Jabber password or starts a Jabber mining job.

## Dedicated messaging services

Overview → Connectors starts with zero configured accounts on a fresh deployment. **Add connector** lists deployed platforms even after setup. Add separate servers or several distinct service accounts on one server. Closing the dialog without saving creates nothing. The counter shows saved accounts. Use the pencil to edit the name and settings together or the trash icon to remove the connector after confirmation. Changes apply only to that row. Use Add connector to keep the existing account when introducing another one.

For the five chat platforms, connector names are optional during setup and default to the platform name. Rename connectors only in Overview → Connectors. Names can repeat. Jarvis identifies the account by configuration ID. For chat platforms, `PATCH /settings/{platform}/{config_id}` updates the name and polling or sync intervals without sending credentials and returns HTTP 204. The name must contain non-whitespace text and can be up to 100 characters. Renaming preserves credentials, routing and invitation history.

The administrator catalog comes from GET /settings/connectors (`{"enabled":["mattermost"]}` for a Mattermost-only site). The frontend requests settings only for those IDs. If a request fails, retry it before adding the service. Failed requests never count as empty configurations. Cohort suggestions exclude Microsoft Graph. Personal connections remain separate.

- Helm uses `slack.enabled`, `jabber.enabled`, `mattermost.enabled`, `teams.enabled` and `telegram.enabled`, all false by default.
- Local Compose starts the five chat connectors by default. Email is optional. An administrator configures each service in Overview → Connectors. Deployment settings supply internal service credentials.
- Deployment flags determine which services are available. Removing a deployment flag hides the connector without deleting its saved credentials.

Counters reflect saved configuration and settings availability. They do not measure live connectivity. `GET /settings/{platform}` returns a `configs` array. `POST /settings/{platform}` creates a configuration and returns HTTP 201 with its `config_id`. For standard chat connectors, updates and removals use `PUT` and `DELETE` on `/settings/{platform}/{config_id}` and return HTTP 204. Cohort suggestions remain platform choices. They do not select a service account.

| Service | Instance and identity | Credential |
| --- | --- | --- |
| Cisco Jabber | XMPP host, bare service JID and optional XEP-0055 directory domain | Service password |
| Slack | Workspace ID and service account user ID | Bot User OAuth Token and App-Level Token |
| Mattermost | Admin-entered site URL and verified account username | Dedicated account token |
| Microsoft Teams | Dedicated work account email | Service password |
| Telegram | Bot ID derived from the token | Bot token from @BotFather |
| Microsoft Graph | Microsoft Entra tenant, client ID and service mailbox | Client secret and Microsoft authorization |
| Email | IMAP and SMTP hosts and ports, trusted receiving server hostname, service mailbox username | Service mailbox password |

### Polling and sync intervals

In **Overview → Connectors**, add a connector or edit the intended service. Enter whole seconds for every applicable interval. New fields start blank. Editing starts with the stored values. Changing an interval preserves credentials, grants, read positions, conversations and pending deliveries.

| Connector | Service polling (seconds) | Recurring sync (seconds) |
| --- | --- | --- |
| Slack | 1–120 | 1–86,400 for personal channels |
| Mattermost | 1–120 | 1–86,400 for continuous personal sync |
| Microsoft Teams | 1–120 | — |
| Cisco Jabber | 1–120 for directory refresh only. XMPP stays live. | — |
| Telegram | 1–20 maximum wait per long poll. Messages can arrive sooner. | — |
| Email | 1–120 for the service inbox | 1–86,400 for personal IMAP imports |
| Microsoft Graph | — | 1–86,400 for service and personal mailboxes |

Create and full update requests require all applicable top-level `poll_interval_seconds` and `sync_interval_seconds` fields. PATCH preserves unchanged valid fields. The console rejects missing, invalid or unsupported intervals in saved configurations and identifies the affected field. Personal connections use their selected service’s schedule. Retry delays, internal job polling, delivery queues and live streams run independently.

### Microsoft Graph mail setup

1. Choose **Overview → Connectors → Add connector → Microsoft Graph**. Register the displayed web redirect URI in the Microsoft Entra app.
2. Enter the connector name, tenant ID, client ID and client secret value. Choose **Save and authorize service mailbox** and sign in with the dedicated service account. Grant access to read and send mail from the service mailbox.
3. Check the mailbox and status in Overview. If consent was cancelled, use **Authorize service mailbox** on the saved row. Repeat setup for each additional service. To edit settings, leave the secret blank to retain it and authorize again if needed.

`GET /settings/graph` supplies the redirect URI and saved configurations. POST creates the service and PUT on `/settings/graph/{config_id}` edits it. Both return the configuration ID. DELETE removes that service. `POST /settings/graph/{config_id}/authorize` starts service consent. For both service and personal authorization, the console navigates to the Microsoft sign-in URL returned by Jarvis. The backend handles `/api/v1/graph/callback`. The console returns to Overview or My connections and reads the current status from Jarvis.

### Email service setup

When Email is enabled, choose **Overview → Connectors → Add connector → Email**. Enter a name, IMAP and SMTP hosts and ports, trusted receiving server hostname, service mailbox username and password. Check the suggested ports against your provider.

Enter the **Trusted receiving server hostname** (`trusted_authserv_id`). Confirm with your mail administrator which server adds the trusted `Authentication-Results` header. Use the identifier before the first semicolon, for example `mx.example.org`. Omit the scheme, port and path. The console trims and lowercases this field.

Set **Service inbox polling interval** (`poll_interval_seconds`) and **Personal IMAP sync interval** (`sync_interval_seconds`) independently. Both are required on create and edit. Verified messages to the service inbox start LibreChat turns. Jarvis replies to the verified sender through the same service in the original thread. Personal imports never trigger replies.

Save each service separately. Re-enter the password when changing the SMTP host, port or mailbox address. Changing an IMAP or SMTP endpoint preserves saved personal connections. Users may need to reconnect before syncing or sending. They can still revoke a saved connection. GET /settings/email lists services. POST creates one, PUT /settings/email/{config_id} edits it and DELETE removes it. These changes return 204. Personal mailbox access is configured separately by its owner.

### Telegram setup

1. In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot` and follow the prompts. Use a dedicated bot without a webhook or another polling client.
2. In **Overview → Connectors → Add connector → Telegram**, give the bot a recognizable name, paste its token and save. Repeat for each bot. The form sends `bot_token` to Jarvis. The saved connector displays the bot ID. Leave the token blank when renaming a bot.
3. Add **Default** to a cohort for standalone users. A private message or plain `/start` can trigger onboarding without an email address or sign-in. The enrollment message starts the welcome flow. The next message begins the conversation. The Users table identifies standalone accounts by numeric Telegram ID across bots. Each bot keeps its own conversation and delivery route.

**Linking is optional.** In **My connections → Telegram**, choose **Link Accounts** for the intended bot. Open the private, five-minute link with your own Telegram account and tap **Start**. Return to Jarvis and select **Check for code**. Compare the displayed Telegram ID with the private bot message. Enter the eight-digit code, confirm ownership and choose **Confirm link**. Never share the link or enter someone else’s code. After confirmation, future messages with that bot use the signed-in account. Existing chats and credentials stay separate.

GET /settings/telegram/links returns each bot’s status and any pending claim. POST to that endpoint issues a link for one `config_id`. The browser keeps the link in memory and opens it only on `https://t.me`. Explicit confirmation sends `config_id`, `claim_id`, `telegram_id` and `code` to POST /settings/telegram/links/confirm. Linked bots can be selected as primary. Telegram supports private messaging only.

### Cisco Jabber setup

1. In Add connector, select Cisco Jabber. Enter the dedicated account’s bare JID and XMPP hostname, without a scheme or port.
2. Enter the XEP-0055 directory service domain (`search_jid`), such as `search.example.org`, and the service password. Leave the directory field blank to disable directory matching. Jarvis uses the configured host and JID for authentication and the optional directory for email lookups. The console submits the directory as a lowercase DNS name or an empty string.
3. List trusted room service domains, one per line. An empty room list disables room joins.
4. Select **Save** to connect the account.

### Slack setup

1. In **Add connector → Slack → Setup help**, copy the app manifest. It enables Socket Mode and interactivity. For an existing Slack app, enable both settings before saving the connector.
2. Install the app in the workspace, paste its Bot User OAuth Token (`xoxb-`) and choose **Fetch IDs** or enter the workspace and bot member IDs manually.
3. Open **Basic Information → App-Level Tokens** in the same Slack app. Generate a token with `connections:write`, paste the `xapp-` token in **App-Level Token** and save. Both tokens are required for every Slack service configuration.

When editing a connector, leave either token field blank to keep its saved value or paste a replacement to rotate it. You cannot clear either token. Fetch IDs sends only the bot token. See [Slack’s app manifest reference](https://docs.slack.dev/reference/app-manifest/) and [Socket Mode guide](https://docs.slack.dev/apis/events-api/using-socket-mode/).

### Microsoft Teams setup

With Teams enabled, open Overview → Connectors → Add connector → Microsoft Teams. Enter the dedicated account’s full email address and password. Choose the Teams Web region from EMEA (default), AMER or APAC. Each Teams configuration has its own region, managed in this form. It saves `region` as `emea`, `amer` or `apac` with the service settings. Changing the region alone keeps the saved password. Select **Save** to connect the account. Leave the password blank on later edits to retain it unless the username changes. The console uses `/api/v1/settings/teams` and never connects directly to Microsoft. The connector requires Microsoft cloud access and stops when interactive authentication is required.

Select Microsoft Teams under Suggested connections in a cohort. Users shows invitation delivery by connector. In Settings → Group chats, search for Microsoft Teams and manage routing individually or in bulk. Teams has no personal import or credential form in My connections.

### Mattermost setup

An administrator connects Mattermost in **Overview → Connectors → Add connector → Mattermost**. Startup leaves the connector unconfigured. No setup script, deployment URL setting or manual service user ID is needed.

1. Optionally name the connector in the Site step. Enter the browser-facing Mattermost URL including any path prefix. Omit team and channel paths. Choose **Continue**.
2. In the Mattermost UI, create or select a dedicated account, join the target team and create a token under Profile → Security → Personal Access Tokens. Ask a Mattermost administrator to enable token access if necessary.
3. Paste the token into **Service account token** and select **Verify account**. Check the displayed username. Select **Replace token** if the identity is wrong.
4. Confirm the verified account and select **Save**. Closing setup before activation saves nothing. The pencil opens Site with the saved name, URL and intervals. Choose **Save settings** to change the name or intervals without entering a token. To edit a site or replace a token, use the arrow to continue, enter the token and select **Save**. Use the trash icon to disconnect it. Use Users for Mattermost onboarding. Disconnecting clears the local credential and routing settings. Revoke the original token separately in Mattermost if needed.

GET returns the saved site and username for each configuration. POST /settings/mattermost/verify checks the supplied `base_url` and `token` without saving. The browser keeps the verified token in memory for the review step and clears it when saving or discarding the review. Only initial setup uses account verification. Edits submit the site URL, name and token directly by PUT. Changing the site requires a new token. Personal imports remain under My connections.

### Service credentials

Enter a credential on first setup or when changing the service identity or instance. Leave it blank to retain the saved credential otherwise. GET omits secrets. Removing a service account deletes its configuration. Saving service settings never sends a message.

Saving changes only the server configuration. Chat progress and primary selections stay unchanged. Saving an edit triggers no platform checks or messages. Jarvis verifies the same chat and user when it processes the next message. A matching ID alone is insufficient. If a real delivery attempt confirms that the primary chat no longer exists, Jarvis clears that selection and sends direct messages on all eligible connections until the user chooses a primary or sends a verified DM. Inconclusive checks do not authorize transferring a binding, resending a message or switching to fallback delivery.

Every saved connector account sends and receives. There is no configured-but-disabled or send-only state. Saving activates the account. Remove the account to stop it. Deployment flags determine platform availability. Authorization checks, trusted room domains, recipient identity checks and personal chat routing preferences still apply.

GS publishes all available LDAP group names and IDs to MongoDB even before any cohorts exist. It queries members only for configured groups. Directory data is scoped by organization alone. GS requires no OIDC settings or authentication secrets from Jarvis or LibreChat. The backend reads the current catalog from MongoDB for `GET /discovery`. Configure LDAP in Helm values under `gs.ldap`, including `emailAttribute`. Set `gs.directorySecret` to the name of an existing Secret containing `LDAP_BIND_DN` and `LDAP_BIND_PASSWORD`. The browser receives no directory credentials. Each connector verifies incoming senders and group members within its own service instance before forwarding messages. For automatic and repeat onboarding, the connector independently finds the recipient on that instance. Invitations require no previous direct message, active session, personal connection or LibreChat account. Ambiguous or missing matches are skipped. Administrators do not configure per-user mappings.

### Primary connection

In My connections, choose where to receive private answers to group messages, including your own. The selector lists eligible service configurations across platforms independently of personal imports. GET /api/v1/settings/primary-connection returns the current user’s `primary` configuration ID or null and a `connections` list with `config_id`, `platform` and `name`. Selecting an option immediately sends PUT to the same endpoint with `{config_id}` and displays the returned settings.

The verified direct message that activates the account sets the primary connection. If Jarvis confirms that the primary is unreachable, it clears the selection. Without a primary, Jarvis sends group results by direct message across all eligible configurations, as for onboarding, until the user selects one or sends a verified direct message that sets it. Jarvis does not retry uncertain sends.

### Group chat choices

Open Settings → Group chats. GET /settings/chats returns the signed-in user's discovery policy and current group chats. Opt out is the initial default and starts newly discovered chats enabled. Opt in starts them disabled. PUT /settings/chats/policy saves policy as opt_out or opt_in. The backend stores each user's choice on discovery. Changing policy never rewrites those choices. Direct messages are outside this list.

Search by chat name, platform, instance, service account, configuration ID or channel ID. Check the server and service account on each row before changing routing. The row ID identifies the individual chat choice even when multiple accounts share a channel. Switch a single row or select several rows. Select all shown acts on filtered results. Changing the search clears selection. The floating bar counts selected chats and disables an action when every selected chat already has that state. Enable all and Disable all submit one PUT /settings/chats with the selected opaque ids and active boolean, up to 10,000 unique IDs per request. The browser waits for success before changing the displayed state. If a response is uncertain, check the next automatic update before retrying.

### Delivery and onboarding

Inviting Jarvis enables routing only. A connector submits each message once with the actual instance, channel, stable message ID, sender and authoritative membership. The backend must check current membership and deliver once to every matched, onboarded member who has that chat enabled. Senders, creators and channel owners have no special priority. Each member has separate LibreChat history per actual channel, personal instructions or their original onboarding default and their own LiteLLM credential. Retrying delivery must preserve these boundaries and avoid duplicates.

The browser only manages preferences. For each eligible delivery, the onboarding worker uses the private LibreChat chat API. The runtime must verify the owner and conversation, use the intended history and personal credential, and save the assistant reply in LibreChat. Jarvis relays only the completed answer or safe generation error (including HTTP 429) from the exact turn triggered by a verified connector message. It never relays answers generated directly in the LibreChat UI. Replies to one-to-one messages stay in the original DM and thread on the same service configuration. For group messages, every eligible member, including the sender, receives their own result by DM through their primary connection or all eligible connections if no primary is set. Jarvis never posts results in the group. Recording an inbound message alone does not establish execution. The frontend requires no Jibre token or browser route.

Discovery alone creates no conversation. The first eligible message starts fresh context for each eligible user on a new channel. Reopening the same Mattermost direct channel resumes its history. Explicitly mapped onboarding replies continue the onboarding conversation.

Administrators initiate individual and repeat onboarding only in Users.

Personal ingestion remains under My connections. Supported workers poll separately configured tasks using the user's own credentials to submit data for indexing. Inviting Jarvis or enabling a group chat does not create an ingestion task. Personal Jabber imports remain local through Alfred.

### Trusted Jabber rooms

In Overview → Connectors → Cisco Jabber, enter exact trusted room service domains, one per line. Omit wildcards, URLs and room names. GET /settings/jabber loads each configuration’s muc_domains through the backend. PUT replaces the complete list, including an explicit empty array when cleared. The default empty list disables room joins without affecting direct messages.

Removing a domain revokes access to its existing rooms on the next connector configuration refresh. Save the updated list without changing the service password. The backend validates the domains and the connector enforces the refreshed list.
