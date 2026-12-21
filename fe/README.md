# Jarvis management console

The web client uses browser modules and native HTML forms. It has no package installation, bundling step, runtime environment variables, or deployment secrets. Use this directory as the Docker build context. Nginx serves public/ on port 8080 as UID/GID 101 with a read-only root and writable /tmp. GET /healthz checks static serving. Replicas are stateless.

In Kubernetes, the ingress terminates public HTTPS. Route `/` to the frontend Service and `/api` to the backend Service on the same public host. The ingress forwards requests over private HTTP by default. Nginx listens on HTTP port 8080, including `/healthz`, without a service certificate or a TLS switch. Keep these Services private and restrict access through the deployment network policies.

Helm and Compose own deployment addresses. The static frontend makes no server-to-server calls and needs no internal DNS names or trust list. Browser requests use relative URLs under `/api/v1/` with same-origin credentials. Keep session cookies HttpOnly and use Secure on HTTPS. Preserve the original browser Origin and configure the backend with the exact public origin, including its scheme and port. Register the URL ending in /api/v1/auth/callback with the identity provider. OIDC is configured exclusively at deployment. LibreChat owns agent and MCP settings.

The Compose gateway serves Jarvis at `/`, the backend at `/api` and LibreChat at `/chat`.

The Mattermost server field accepts HTTP and HTTPS. Onboarding links use the configured LibreChat origin and path prefix, ending in `/c/<conversation-id>`. Both web schemes are accepted without an HTTP host list or extra opt-in. Links containing embedded credentials are rejected. The frontend never rewrites a configured scheme or disables certificate verification.

HTTP leaves traffic unencrypted. Use verified HTTPS when credentials or messages traverse untrusted networks. Identity providers can impose their own issuer and callback rules. Browser secure-context restrictions may limit clipboard access over HTTP.

The browser loads GET /api/v1/me using the session cookie. A 401 opens the login screen. Sign-in navigates to GET /api/v1/auth/login and sign-out uses POST /api/v1/auth/logout. All remaining routes below are relative to /api/v1.

| Screen | Access | Backend calls |
| --- | --- | --- |
| #overview | Administrator | GET /overview/users, GET /analytics and POST /onboarding/again |
| #search | Signed in | POST /search |
| #library | Signed in | GET /resources and /resources/{id}, POST /resources/{id}/pull, GET /copies and /copies/{id} |
| #catalog | Administrator | GET and POST /admin/resources, PUT and DELETE /admin/resources/{id} |
| #settings | Signed in | GET /settings, PUT /settings/prompt and PUT /settings/litellm |

The backend enforces roles and document access. The UI displays only configured flags for existing credentials. New keys and secrets are cleared on submission, including on failure. The browser does not persist credentials in application storage or display API error bodies. Search results and provenance are rendered as text.

## Site branding

The frontend serves three public files under `/branding/`. Override individual files in `/srv/jarvis/branding/` at deployment. Keep the other bundled files in place. No rebuild is needed.

- `site.json` defaults to `{"name":"Assistant","title":"Management"}`. The navigation bar uses `name`. Browser tabs show the current page followed by `title`. Missing or blank values retain neutral defaults.
- `logo.svg` is the navigation image, displayed at 34 × 34 pixels on a dark background.
- `favicon.svg` is the browser icon.

Use trusted, self-contained SVG images and public display strings only. The console loads these files from the same origin without delaying sign-in. Reload the page after changing the files.

## User overview

Search narrows the population before the server counts users. Choose Total, Active (rolling seven days), Inactive (older activity), Invited (never active) or Walk-in (contacted Jarvis without a configured group). Walk-ins can overlap other categories. GET /overview/users takes `q`, `filter`, `offset` and `limit=50`. Search, filter and page changes clear the current page selection. Times use the browser’s local time zone.

Hover over a row or focus its message button to onboard one user again. The button stays visible on touch devices. Select several rows for the floating **Onboard again** action. After confirmation, the browser sends the selected IDs once as `user_ids` to POST /onboarding/again and displays each result, including unmatched users. The backend selects the first enabled matching preset by priority then group ID, preserves personal changes and queues messages for verified direct recipients on administrator-enabled services. A queued result does not confirm delivery.

### Permanent user deletion

In Overview, use the trash button on a single user’s row. Check the name and user ID, type `DELETE` and choose **Delete permanently**. Cancel or Escape closes the dialog without sending a request. There is no bulk delete action. The current administrator’s row has no delete button.

The console sends one `DELETE /overview/users/{uid}` with JSON `{"confirm":"<uid>"}`. The backend authorizes the administrator and rejects self-deletion. HTTP 202 with `status: pending` means cleanup was requested. The refreshed list does not certify completion. The console never retries automatically. Check the account status if the response is uncertain.

Cleanup covers sessions, personal credentials, jobs, Chat data and search records. Other users’ data, shared records and external LDAP, messaging and LiteLLM accounts remain intact.

### First enrollment

The Verified user menu in Group onboarding is for first enrollment. Discovery excludes enrolled users and expired verifications. Refresh after directory sync or sign-in, or use Overview for repeat onboarding.

## Resource library

Open Resource library → Available to search skills, agents and prompt templates by name, description or type. Preview loads the current original. Save personal copy sends a bodyless POST without query parameters. The first pull saves a snapshot in Jarvis. A repeat returns the same unchanged copy. My copies reads owner-only snapshots and offers Copy text. Copies persist after a source changes, disappears or becomes inaccessible. They do not subscribe to changes or automatically install anything in LibreChat.

The backend verifies the signed-in subject and current OIDC UserInfo groups independently for every catalog list, preview and pull, including direct IDs. The browser sends no membership assertions and stores no group list. Search and type filters operate only on returned resources. The same-origin HttpOnly credential cookie (Secure on HTTPS) is scoped to /api/v1/resources. If the catalog credential expires, the console checks GET /me. A valid Jarvis session keeps My copies available and shows a sign-in link to renew catalog access. An expired Jarvis session returns to normal sign-in. If access cannot be verified, the console clears catalog results. Personal copies use the Jarvis session independently.

Manage resources is a separate administrator screen. Create hidden drafts, publish to any of 1–100 exact audience group IDs, edit or remove an original. Audience IDs are resource access rules. They never identify which groups the current user belongs to. The regular library always uses the same filtered endpoints, including for administrators. Resource content is displayed as plain text.

## Personal settings

GET /settings returns the signed-in user's system_prompt and litellm_key_configured flag. Save instructions independently with PUT /settings/prompt and a JSON object containing system_prompt (up to 16,000 characters). A successful update returns 204. Saving an empty or whitespace-only prompt restores the copied onboarding default. The backend stores the personal prompt encrypted in MongoDB.

Each new channel conversation starts with fresh history under its verified LibreChat owner. It uses the owner's personal instructions when present, otherwise the copied onboarding default. Required safety instructions remain in effect. Existing conversations and the original group onboarding prompt are unchanged.

PUT /settings/litellm accepts api_key separately. A successful save confirms storage in Jarvis. GET /settings reports litellm_status separately because synchronization to the owner's LibreChat account can be pending or blocked. Provider confirmation indicates credential presence only. The browser never receives a saved key, supplies a model request override or embeds a key in a conversation. No proxy token or LiteLLM deployment secret is needed in the frontend.

### LibreChat authorization

Settings uses the Jarvis session and the same-origin API. The backend authorizes each credential or chat operation and obtains a short-lived, single-use token from Jibre for the private LibreChat API. Keep these internal endpoints off the public ingress. The browser receives no service tokens or signing material.

## Group onboarding and messaging connections

Administrators use #groups to select discovered groups and prioritize one-time templates. GET /discovery lists groups and verified candidates. POST /onboarding/direct accepts uid and preset_id. Only the copied defaults persist. Suggested platforms in the greeting have no effect on permissions.

Signed-in users open #connections or follow a Jarvis link such as /?platform=slack from LibreChat. Only a recognized platform name is forwarded during SSO. GET /onboarding provides chat links. GET /platforms provides authorized account settings and job status. Refresh reloads saved values and clears unsaved edits.

For Slack and Mattermost, PUT /platforms/{platform} sends configuration and credentials directly to Jarvis over the current browser origin. Slack takes workspace, user and channel IDs plus a user OAuth token. Mattermost takes channel IDs and a personal token, with the server URL supplied by the backend. Secrets are never populated from GET responses or sent to LibreChat. POST /platforms/{platform}/mine queues a pull. DELETE /platforms/{platform} disconnects the account.

All environments require exact membership in the configured OIDC administrator group. Compose uses `OIDC_ADMIN_GROUP=/jarvis/admins` for Keycloak and mock OIDC. Manage membership in LDAP. Keycloak requests the `groups` scope. The mock keeps its existing scopes and must still supply group membership. The backend denies administrator privileges for missing or invalid group claims. The frontend shows administrator controls only when `GET /api/v1/me` returns the boolean `admin: true`. Profile email is for display only.

## Jabber

Verified onboarded users can import Jabber data through Alfred. My connections reads the Jabber entry in GET /platforms for entitlement and upload token status. POST /alfred/jabber/token creates or replaces an upload-only token. Copy it into Alfred before hiding it, refreshing or leaving the screen. DELETE /alfred/jabber/token revokes it. Jarvis never asks for a personal Jabber password or starts a Jabber mining job.

## Dedicated messaging services

Administrators can expand Cisco Jabber, Slack or Mattermost independently in Settings. Each uses GET, PUT and DELETE /settings/{platform}. Use a dedicated Jarvis account for each service instance. Personal connections and Alfred uploads are separate.

| Service | Instance and identity | Credential |
| --- | --- | --- |
| Cisco Jabber | Approved XMPP host and bare service JID | Service password |
| Slack | Workspace ID and Jarvis service user ID | Service token |
| Mattermost | Server URL matching MATTERMOST_URL and Jarvis service user ID | Service token |

Enter a credential on first setup or when changing the service identity or instance. Leave it blank to retain the saved credential otherwise. GET omits secrets. Removing a service account deletes its configuration. Saving service settings never sends a message.

Enable the service and opt in to receiving direct messages and invited chats. Receiving defaults to off. For Jabber, outbound recipients are required only while the service is enabled and receiving is off. Both switches may be off with no recipients.

Group sync discovers LDAP users and tracks group membership. Each connector verifies incoming senders and group members within its own service instance before forwarding messages. For automatic and repeat onboarding, the connector independently finds the recipient on that instance. Invitations require no previous direct message, active session, personal connection or LibreChat account. Ambiguous or unverified matches are skipped. Administrators do not configure per-user mappings.

### Group chat choices

Open Settings → Group chats. GET /settings/chats returns the signed-in user's discovery policy and current group chats. Opt out is the initial default and starts newly discovered chats enabled. Opt in starts them disabled. PUT /settings/chats/policy saves policy as opt_out or opt_in. The backend stores each user's choice on discovery. Changing policy never rewrites those choices. Direct messages are outside this list.

Search by chat name, platform, instance or channel ID. Switch a single row or select several rows. Select all shown acts on filtered results. Searching again or refreshing clears selection. The floating bar counts selected chats and disables an action when every selected chat already has that state. Enable all and Disable all submit one PUT /settings/chats with the selected opaque ids and active boolean, up to 10,000 unique IDs per request. The browser waits for success before changing the displayed state. If a response is uncertain, refresh to retrieve the saved state.

### Delivery and onboarding

Inviting Jarvis enables routing only. A connector submits each message once with the actual instance, channel, stable message ID, sender and authoritative membership. The backend must check current membership and deliver once to every verified, onboarded member who has that chat enabled. Senders, creators and channel owners have no special priority. Each member has separate LibreChat history per actual channel, personal instructions or their original onboarding default and their own LiteLLM credential. Retrying delivery must preserve these boundaries and avoid duplicates.

The browser only manages preferences. For each eligible delivery, the onboarding worker uses the private LibreChat chat API. The runtime must verify the owner and conversation, use the intended history and personal credential, and save the assistant reply in LibreChat without relaying it to the source channel. Recording an inbound message alone does not establish execution. The frontend requires no Jibre token or browser route.

Discovery alone creates no conversation. The first eligible message starts fresh context for each eligible user on a new channel. Reopening the same Mattermost direct channel resumes its history. Explicitly mapped onboarding replies continue the onboarding conversation.

Administrators can request a single direct onboarding message from an enabled service independently of receiving. Use the saved account's separate onboarding form, review the destination and confirm. POST /settings/{platform}/onboard accepts recipient (stable platform user ID or bare JID, up to 512 characters) and text (up to 4,000 characters). HTTP 202 confirms acceptance only. The console never retries a send automatically.

Personal ingestion remains under My connections. Supported workers poll separately configured tasks using the user's own credentials to submit data for indexing. Inviting Jarvis or enabling a group chat does not create an ingestion task. Personal Jabber imports remain local through Alfred.

### Trusted Jabber rooms

In Settings → Messaging services → Cisco Jabber, enter exact trusted room service domains, one per line. Omit wildcards, URLs and room names. GET /settings/jabber loads muc_domains from MongoDB through the backend. PUT replaces the complete list, including an explicit empty array when cleared. The default empty list disables room joins without affecting direct messages.

Removing a domain revokes access to its existing rooms on the next connector configuration refresh. Save the updated list without changing the service password. The backend validates the domains and the connector enforces the refreshed list.
