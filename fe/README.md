# Jarvis management console

The console uses React, TanStack Query, strict TypeScript and Ant Design. The browser entry point is `index.html`, with components in `src/` and public branding in `public/branding/`. Use `fe/` as the Docker build context.

## Local development through nginx

Start the project with the existing Compose launcher (`./local/start.sh` or **Jarvis Docker**). After migrating from the static client, rebuild once with that launcher so the FE container runs the Dockerfile’s `development` target. Open the existing gateway at `http://localhost:8080/` or the configured browser origin.

Compose mounts `src/`, `index.html` and `public/` read-only under `/app`. Vite polls these paths to pick up Docker Desktop edits. The React plugin provides Fast Refresh for component edits. Changes to HTML or static assets can reload the page. The browser connects to `/__vite_hmr` on the same origin. The gateway forwards the host and WebSocket upgrade to `fe:8080`. No separate Vite port is exposed. `VITE_ALLOWED_HOST` is the public development hostname without scheme or port. Keep secrets out of Vite variables and public files.

Whenever you add an FE dependency, rebuild the development image yourself without waiting for a separate user request. From the repository root, run `docker build --target development -t jarvis-fe:local ./fe`. Also rebuild after other dependency changes or edits to the Dockerfile or Vite configuration. If refresh stops, check that the development target is selected, the mounts match the current checkout and the browser’s WebSocket request to `/__vite_hmr` receives HTTP 101.

## Production

The Docker build stage installs dependencies with Node 22 and runs `npm run build` to type-check and bundle the app with Vite. The final `production` stage copies only the built `dist/` assets into nginx. Ant Design generates styles at runtime, so the nginx content security policy permits inline styles while keeping scripts same-origin. Production needs no Node runtime, HMR proxy or frontend credentials. Nginx runs on port 8080 as UID/GID 101 with a read-only root and writable `/tmp`. GET /healthz checks static serving. Replicas are stateless.

In Kubernetes, the ingress terminates public HTTPS. Route `/` to the frontend Service and `/api` to the backend Service on the same public host. The ingress forwards requests over private HTTP by default. Nginx listens on HTTP port 8080, including `/healthz`, without a service certificate or a TLS switch. Keep these Services private and restrict access through the deployment network policies.

Helm and Compose own deployment addresses. The static frontend makes no server-to-server calls and needs no internal DNS names or trust list. Browser requests use relative URLs under `/api/v1/` with same-origin credentials. Keep session cookies HttpOnly and use Secure on HTTPS. Preserve the original browser Origin and configure the backend with the exact public origin, including its scheme and port. Register the URL ending in /api/v1/auth/callback with the identity provider. OIDC is configured exclusively at deployment. LibreChat owns agent and MCP settings.

The Compose gateway serves Jarvis at `/`, the backend at `/api` and LibreChat at `/chat`.

An administrator selects the Mattermost site in Overview → Connectors. Onboarding links use the configured LibreChat origin and path prefix, ending in `/c/<conversation-id>`. Both web schemes are accepted without an HTTP host list or extra opt-in. Links containing embedded credentials are rejected. The frontend never rewrites a configured scheme or disables certificate verification.

HTTP leaves traffic unencrypted. Use verified HTTPS when credentials or messages traverse untrusted networks. Identity providers can impose their own issuer and callback rules. Browser secure-context restrictions may limit clipboard access over HTTP.

Local Compose provides an LDAP-backed OIDC issuer for Jarvis and LibreChat. Helm installations must supply the issuer explicitly through deployment values or a configured Secret. The console has no provider default or provider-specific logic. Request `openid profile email groups` and use the same issuer URL for browser and server discovery.

The browser loads GET /api/v1/me using the session cookie. A missing or expired session automatically starts OIDC through GET /api/v1/auth/login. The browser redirects to the configured sign-in provider and returns to Jarvis after authentication. Only recognized connection platforms are forwarded. The browser stores a timestamp in sessionStorage to limit automatic redirects to one per tab per five minutes. Repeated failures or blocked storage show a manual retry. Explicit sign-out uses POST /api/v1/auth/logout and waits for a reload before starting another session. Routes below are relative to /api/v1 unless a full /api/ path is shown.

| Screen | Access | Backend calls |
| --- | --- | --- |
| #overview | Administrator | GET /overview/users, /discovery and /analytics, GET/POST /cohorts, PUT/DELETE /cohorts/{id}, GET/PUT /admin/walk-in-error, GET/POST /admin/resources and PUT/DELETE /admin/resources/{id} for skills, POST /onboarding/direct and /onboarding/again, DELETE /overview/users/{uid}, GET /settings/connectors, GET/POST /settings/{platform}, PUT/PATCH/DELETE /settings/{platform}/{config_id}, POST /settings/mattermost/verify |
| #search | Signed in | POST /search |
| #library | Signed in | GET /resources and /resources/{id}, POST /resources/{id}/pull, GET /copies and /copies/{id} |
| #catalog | Administrator | GET and POST /admin/resources, PUT and DELETE /admin/resources/{id} |
| #connections | Signed in | GET /platforms and /onboarding, PUT and DELETE /platforms/{platform}, POST /platforms/{platform}/mine, POST and DELETE /alfred/jabber/token |
| #settings | Signed in | GET /settings, PUT /settings/prompt and PUT /settings/litellm, GET and PUT /settings/chats, PUT /settings/chats/policy |

The backend enforces roles and document access. The UI displays only configured flags for existing credentials. The Mattermost setup wizard holds a verified token in memory until save or cancellation. Other key and credential inputs are cleared on submission, including on failure. The browser does not persist credentials in application storage or display API error bodies. Search results and provenance are rendered as text.

## Site branding

The frontend serves three public files under `/branding/`. Override individual files in `/srv/jarvis/branding/` at deployment. Keep the other bundled files in place. No rebuild is needed.

- `site.json` defaults to `{"name":"Assistant","title":"Management"}`. The navigation bar uses `name`. Browser tabs show the current page followed by `title`. Missing or blank values retain neutral defaults.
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

## Resource library

Open Resource library → Available to search skills, agents and prompt templates by name, description or type. Preview loads the current original. Save personal copy sends a bodyless POST without query parameters. The first pull saves a snapshot in Jarvis. A repeat returns the same unchanged copy. My copies reads owner-only snapshots and provides a copy button. Copies persist after a source changes, disappears or becomes inaccessible. They do not subscribe to changes or automatically install anything in LibreChat.

The backend verifies the signed-in subject and current OIDC UserInfo groups independently for every catalog list, preview and pull, including direct IDs. The browser sends no membership assertions and stores no group list. Search and type filters operate only on returned resources. The same-origin HttpOnly credential cookie (Secure on HTTPS) is scoped to /api/v1/resources. If the catalog credential expires, the console checks GET /me. A valid Jarvis session keeps My copies available and shows a sign-in link to renew catalog access. An expired Jarvis session returns to normal sign-in. If access cannot be verified, the console clears catalog results. Personal copies use the Jarvis session independently.

Administrators manage skills in **Overview → Skills**, immediately above Cohorts. The badge counts configured skills. Select **Add skill** and enter a name, optional description and `skills.md` content. Search **Allowed groups** by directory name or ID and select 1–100 distinct LDAP groups. To add a group before sync, type the ID and choose **Add exact LDAP ID**. All LDAP groups can grant skill access. You can configure **Show in onboarding** and its message before adding a group to Cohorts. In the skill list and editor, hover over, focus or tap the warning icon to see why that group’s settings have no effect yet. If a group leaves all cohorts, its access, switch and message remain saved. A failed cohort lookup does not block editing or saving. Saving immediately makes the skill available to authorized members. Jarvis generates a copyable ID. Expand the group count to review assignments. Select **Edit** to change or remove the skill.

Each selected group has a **Show in onboarding** switch, initially off. Turning it on requires a nonblank message for that group. Turning it off leaves group access intact. Removing and reselecting a group during the same edit restores its draft switch and message. The admin API stores the Markdown in `body` and sends `groups` as an array of objects containing `group_id`, `show_in_onboarding` and `onboarding_message`. Skills have no publication flag or shared onboarding message.

The first matching cohort supplies the invitation text. Manual enrollment uses the selected cohort. Each skill contributes at most one message from the member’s explicit cohort groups with **Show in onboarding** turned on. Messages follow cohort order. Default does not count as group membership.

Manage resources remains the administrator screen for agents and prompt templates. Create hidden drafts, publish to any of 1–100 exact audience group IDs, edit or remove an original. Audience IDs are resource access rules. They never identify which groups the current user belongs to. The regular library always uses the same filtered endpoints, including for administrators. Resource content is displayed as plain text.

## Personal settings

GET /settings returns the personal override `system_prompt`, copied default `onboarding_system_prompt` and `litellm_key_configured` flag. Settings shows the effective prompt and its source. Edit starts with that text. Saving an unchanged default creates no override. Background refreshes preserve drafts, and Cancel shows the latest saved value. Save instructions independently with PUT /settings/prompt and a JSON object containing system_prompt (up to 16,000 characters). A successful update returns 204. Saving an empty or whitespace-only prompt restores the copied onboarding default. The backend stores the personal prompt encrypted in MongoDB.

Each new channel conversation starts with fresh history under its verified LibreChat owner. It uses the owner's personal instructions when present, otherwise the copied onboarding default. Required safety instructions remain in effect. Existing conversations and the original cohort prompt are unchanged.

Settings displays a fixed mask for a saved LiteLLM key. Edit opens an empty replacement field. Save submits the new key, and Cancel clears the draft without making a request. PUT /settings/litellm accepts api_key separately. A successful save confirms storage in Jarvis. GET /settings reports litellm_status separately because synchronization to the owner's LibreChat account can be pending or blocked. Provider confirmation indicates credential presence only. The browser never receives a saved key, supplies a model request override or embeds a key in a conversation. No proxy token or LiteLLM deployment secret is needed in the frontend.

### LibreChat authorization

Settings uses the Jarvis session and the same-origin API. The backend authorizes each credential or chat operation and calls `POST /v1/token` on standalone Jibre. Jibre resolves the LibreChat account in MongoDB and returns a native LibreChat JWT that the backend can reuse for 60 seconds to call the private LibreChat API directly. LibreChat runs unchanged, with no injected code. Keep these internal endpoints off the public ingress. The browser receives no service tokens or signing material.

## Cohorts and messaging connections

In **Overview → Cohorts**, select **Add cohort**. Choose one or more groups by name or ID. Before sync, enter an ID and choose **Add exact LDAP ID**. **Default (walk-ins only)** welcomes an unenrolled walk-in on their next verified direct message. Adding Default alone does not enroll or message waiting users. Automatic LDAP onboarding requires a matching configured group. New group-specific cohorts appear above Default.

Drag a row or use the arrows to change the order. Changes save automatically. Jarvis uses the matching cohort with the lowest priority number. Choose **Edit** to change the prompt, onboarding message and suggested connections or remove a cohort. On every platform, invitations show the cohort message followed by selected skill names and messages. Jarvis does not append a sign-in URL or suggested connections. Only Mattermost uses bullets and buttons. Defaults are copied once and grant no permissions.

When no cohort includes Default, edit **Walk-in reply** directly above the cohort list. Save a custom reply of up to 4,000 characters or clear the input and select **Restore default**.

GET and PUT `/admin/walk-in-error` return `message` (the saved override, empty when unset) and `default_message` (the editor placeholder). PUT accepts only `{"message":"..."}`. A missing, empty or whitespace-only override uses “We couldn’t onboard you automatically. Please contact your administrator for access.”

Only verified, unenrolled walk-ins who match no cohort receive the active reply, once per incoming direct message through the same connector account and channel. Jarvis skips LibreChat processing for answered messages. A missing override never causes a message to be queued. Account binding and activity checks still apply, and the sender remains eligible for later onboarding.

`GET /cohorts` lists cohorts. Create with `POST /cohorts` and edit or remove with `PUT` or `DELETE /cohorts/{id}`. Reordering uses the existing cohort update endpoint. The server generates the cohort ID. `GET /discovery` supplies directory suggestions and eligible users. For manual enrollment, Users → Onboard user submits `uid` and the selected `cohort_id` to `POST /onboarding/direct`.

Signed-in users open #connections or follow a Jarvis link such as /?platform=slack from LibreChat. Only a recognized platform name is forwarded during SSO. GET /onboarding provides chat links. GET /platforms provides authorized account settings and job status. Background updates keep connection status current without resetting an unchanged form.

For Slack and Mattermost, PUT /platforms/{platform} sends configuration and credentials directly to Jarvis over the current browser origin. Slack takes workspace, user and channel IDs plus a user OAuth token. For Mattermost, select the site and service account listed in `GET /platforms` under `sites`. The console sends the selected `config_id` alongside `channel_ids` in `config`. It never picks the first server or account. Changing the selection clears the draft token and channel IDs. Saving replaces the user’s single Mattermost import binding. Mining uses the saved binding. Secrets are never populated from GET responses or sent to LibreChat. POST /platforms/{platform}/mine queues a pull. DELETE /platforms/{platform} disconnects the account.

All environments require exact membership in the configured OIDC administrator group. Manage membership in LDAP and configure the OIDC issuer to include the administrator group in the standard `groups` claim. The backend denies administrator privileges for missing or invalid group claims. The frontend shows administrator controls only when `GET /api/v1/me` returns the boolean `admin: true`. The browser displays the profile email and leaves matching to the backend.

Sign-in uses the authenticated OIDC `email` after trimming and case folding. It requires no LDAP lookup, sync record or cohort. Connector accounts require an unambiguous match within the organization. No email verification flag or custom claim is required. **Self-assigned addresses can allow impersonation. Self-assigned groups can grant unauthorized access, including administrator privileges.** Restrict group assignment to trusted administrators or directory synchronization. Restrict email assignment to trusted administrators or authoritative directory synchronization on the identity provider and each messaging service.

The internal user ID is derived from the organization and normalized email. The normalized email is stored encrypted. Jarvis retains no immutable LDAP user ID. A change to the normalized address creates a new identity. **Reusing an address can expose the previous owner’s data** because the same address in the same organization produces the same user ID. Avoid recycling addresses and never transfer existing account bindings automatically.

OIDC subjects and native connector IDs are used for authentication and binding checks. When changing issuers, update both clients, check callback URLs and require fresh sign-in. LibreChat grants retain the actual owner and OpenID identifiers.

## Jabber

Onboarded LDAP users can import Jabber data through Alfred. My connections reads the Jabber entry in GET /platforms for entitlement and upload token status. POST /alfred/jabber/token creates or replaces an upload-only token. Copy it into Alfred before hiding it, refreshing or leaving the screen. DELETE /alfred/jabber/token revokes it. Jarvis never asks for a personal Jabber password or starts a Jabber mining job.

## Dedicated messaging services

Overview → Connectors starts with zero configured accounts on a fresh deployment. **Add connector** lists deployed platforms even after setup. Add separate servers or several distinct service accounts on one server. Closing the dialog without saving creates nothing. The counter shows saved accounts. Use the pencil to edit the name and settings together or the trash icon to remove the connector after confirmation. Changes apply only to that row. Use Add connector to keep the existing account when introducing another one.

Connector names are optional during setup and default to the platform name. Rename connectors only in Overview → Connectors. Names can repeat. Jarvis identifies the account by configuration ID. `PATCH /settings/{platform}/{config_id}` sends only `{"name":"..."}` and returns HTTP 204. The name must contain non-whitespace text and can be up to 100 characters. Renaming preserves credentials, routing and invitation history.

The administrator catalog comes from GET /settings/connectors (`{"enabled":["mattermost"]}` for a Mattermost-only site). The frontend requests settings only for those IDs. If a request fails, retry it before adding the service. Failed requests never count as empty configurations. Cohorts use the same catalog for new suggestions. Personal connections remain separate.

- Helm uses `slack.enabled`, `jabber.enabled`, `mattermost.enabled` and `teams.enabled`, all false by default.
- Local Compose offers all four connectors by default. An administrator configures each service in Overview → Connectors. Deployment settings supply internal service credentials.
- Deployment flags determine which services are available. Removing a deployment flag hides the connector without deleting its saved credentials.

Counters reflect saved configuration and settings availability. They do not measure live connectivity. `GET /settings/{platform}` returns a `configs` array. `POST /settings/{platform}` creates a configuration and returns HTTP 201 with its `config_id`. Updates and removals use `PUT` and `DELETE` on `/settings/{platform}/{config_id}` and return HTTP 204. Cohort suggestions remain platform choices. They do not select a service account.

| Service | Instance and identity | Credential |
| --- | --- | --- |
| Cisco Jabber | XMPP host, bare service JID and optional XEP-0055 directory domain | Service password |
| Slack | Workspace ID and Jarvis service user ID | Service token |
| Mattermost | Admin-entered site URL and verified account username | Dedicated account token |
| Microsoft Teams | Dedicated work account email | Service password |

### Cisco Jabber setup

1. In Add connector, select Cisco Jabber. Enter the dedicated account’s bare JID and XMPP hostname, without a scheme or port.
2. Enter the XEP-0055 directory service domain (`search_jid`), such as `search.example.org`, and the service password. Leave the directory field blank to disable directory matching. Jarvis uses the configured host and JID for authentication and the optional directory for email lookups. The console submits the directory as a lowercase DNS name or an empty string.
3. List trusted room service domains and allowed outbound recipients in their separate fields, one per line. Use bare JIDs for recipients. An empty room list disables room joins.
4. Select **Save** to connect the account.

### Slack setup

1. In Add connector, select Slack. Enter the workspace ID (the segment beginning with T in the Slack client URL).
2. Copy the dedicated account’s member ID from its Slack profile. Enter that ID and its service token for the same workspace.
3. Select **Save** to connect the account.

### Microsoft Teams setup

With Teams enabled, open Overview → Connectors → Add connector → Microsoft Teams. Enter the dedicated account’s full email address and password. Choose the Teams Web region from EMEA (default), AMER or APAC. Each Teams configuration has its own region, managed in this form. It saves `region` as `emea`, `amer` or `apac` with the service settings. Changing the region alone keeps the saved password. Set allowed outbound recipients by full email address, one per line. Select **Save** to connect the account. Leave the password blank on later edits to retain it unless the username changes. The console uses `/api/v1/settings/teams` and never connects directly to Microsoft. The connector requires Microsoft cloud access and stops when interactive authentication is required.

Select Microsoft Teams under Suggested connections in a cohort. Users shows invitation delivery by connector. In Settings → Group chats, search for Microsoft Teams and manage routing individually or in bulk. Teams has no personal import or credential form in My connections.

### Mattermost setup

An administrator connects Mattermost in **Overview → Connectors → Add connector → Mattermost**. Startup leaves the connector unconfigured. No setup script, deployment URL setting or manual service user ID is needed.

1. Optionally name the connector in the Site step. Enter the browser-facing Mattermost URL including any path prefix. Omit team and channel paths. Choose **Continue**.
2. In the Mattermost UI, create or select a dedicated account, join the target team and create a token under Profile → Security → Personal Access Tokens. Ask a Mattermost administrator to enable token access if necessary.
3. Paste the token into **Service account token** and select **Verify account**. Check the displayed username. Select **Replace token** if the identity is wrong.
4. Confirm the verified account and select **Save**. Closing setup before activation saves nothing. The pencil opens Site with the saved name and URL. If only the name changes, choose **Save name** to skip token verification. To edit a site or replace a token, choose **Continue**, enter the token and select **Save**. Use the trash icon to disconnect it. Use Users for Mattermost onboarding. Disconnecting clears the local credential and routing settings. Revoke the original token separately in Mattermost if needed.

GET returns the saved site and username for each configuration. POST /settings/mattermost/verify checks the supplied `base_url` and `token` without saving. The browser keeps the verified token in memory for the review step and clears it when saving or discarding the review. Only initial setup uses account verification. Edits submit the site URL, name and token directly by PUT. Changing the site requires a new token. Personal imports remain under My connections.

### Service credentials

Enter a credential on first setup or when changing the service identity or instance. Leave it blank to retain the saved credential otherwise. GET omits secrets. Removing a service account deletes its configuration. Saving service settings never sends a message.

Saving changes only the server configuration. Chat progress and primary selections stay unchanged. Saving an edit triggers no platform checks or messages. Jarvis verifies the same chat and user when it processes the next message. A matching ID alone is insufficient. If a real delivery attempt confirms that the primary chat no longer exists, Jarvis clears that selection and sends direct messages on all eligible connections until the user chooses a primary or sends a verified DM. Inconclusive checks do not authorize transferring a binding, resending a message or switching to fallback delivery.

Every saved connector account sends and receives. There is no configured-but-disabled or send-only state. Saving activates the account. Remove the account to stop it. Deployment flags determine platform availability. Authorization checks, trusted room domains, recipient restrictions and personal chat routing preferences still apply.

GS publishes all available LDAP group names and IDs to MongoDB even before any cohorts exist. It queries members only for configured groups. Directory data is scoped by organization alone. GS requires no OIDC settings or authentication secrets from Jarvis or LibreChat. The backend reads the current catalog from MongoDB for `GET /discovery`. Configure LDAP in Helm values under `gs.ldap`, including `emailAttribute`. Set `gs.directorySecret` to the name of an existing Secret containing `LDAP_BIND_DN` and `LDAP_BIND_PASSWORD`. The browser receives no directory credentials. Each connector verifies incoming senders and group members within its own service instance before forwarding messages. For automatic and repeat onboarding, the connector independently finds the recipient on that instance. Invitations require no previous direct message, active session, personal connection or LibreChat account. Ambiguous or missing matches are skipped. Administrators do not configure per-user mappings.

### Primary Jarvis connection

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
