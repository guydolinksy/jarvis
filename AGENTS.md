# Jarvis component coordination

## Site branding and installation

Use only `branding.name` for site identity and title in Helm and only `name` in public site.json. Default to Assistant. Derive navigation, browser and Chat titles, manifest names and backend SITE_NAME from it. This replaces the separate title setting and the proposed title-only configuration. Keep icon settings independent.

Keep registry and namespace examples site-neutral. Exclude internal organization names, private registry endpoints, repository project names and the site-specific request document from the checkout. This supersedes the original request for site-specific publication documentation. Keep the Jarvis and Donna display-name examples.

One release must support Jarvis, Donna and arbitrary site names from external configuration. Never hard-code Donna as a replacement. Prefer neutral feature names and use the configured name for explicit assistant identity. Display changes must preserve credential lookup, workflow behavior, machine IDs and saved content. For this branding and ECK assignment prepare source changes only, including local configuration. Do not apply them to running services, test, publish, push or deploy. This supersedes automatic Compose application for this assignment only. Keep Helm chart publication independent of Docker image destinations. Package ECK and its CRDs alongside the single bundled Elasticsearch instance.

Use only clear, explicit interfaces for integrations. Never depend on Helm template rendering order or mutate another chart's values during rendering to configure it.

Always start design work with what the user sees and does. Describe the user experience before defining components, APIs or storage.

Read JARVIS-SERVER-PLAN.md. The be, fe, chart, mcp, jibre, common, gs, ci and alfred components live at the root. The alfred desktop client is separate from the alfred-connector owner of connector/alfred/. The slack, jabber, mattermost, teams, telegram and email owners work in connector/<platform>/. Work in your own directory. Each component owns its container build definition and configuration documentation. Coordinate shared contracts early.

## Standalone Jibre

Jibre runs separately with direct MongoDB access and exposes only POST /v1/token. The request body contains only email. Return a native LibreChat access JWT in access_token with expires_in 60 and owner_id. The token is reusable until expiry, exactly 60 seconds after issuance. No grant storage, redemption or proxy endpoints. BE and onboarding use the bearer directly against native LibreChat APIs after checking the expected owner. Only Jibre and LibreChat hold the access-token signing secret. Keep refresh and encryption secrets in LibreChat. Keep LibreChat stock without hooks, preloads, private listeners or Jarvis code mounts. This supersedes earlier single-use and proxy designs.

## User deletion

Delete users synchronously from Jarvis only. Return success only after Jarvis cleanup completes. Never queue deletion or return a pending state. Remove the user's stored LibreChat IDs and mappings from Jarvis. Leave LibreChat entirely untouched, including accounts, conversations and files. This supersedes earlier guidance to include LibreChat in user deletion or defer cleanup.
Do not store or consult a user deletion marker. A deleted person still in a configured LDAP group is eligible for fresh discovery and onboarding on the next sync.

## LDAP user identity

GS must have no OIDC dependency whatsoever. Use only organization and normalized email for LDAP user identity, and organization and group ID for the directory catalog and cohort group references. Do not pass an issuer, sign-in Secret or LDAP subject attribute to GS. OIDC remains required for Jarvis and LibreChat sign-in only, with an explicit provider in Helm.

Use organization and normalized email as the internal identity for domain users and email-based walk-ins. Trim whitespace and casefold addresses. Trust the email on the authenticated user object for sign-in without requiring an LDAP match, a GS record, a preset or an email verification flag. GS discovers all available LDAP group names and IDs, even before any groups are configured, and publishes the organization-scoped catalog to MongoDB. BE reads MongoDB and FE cohort editor lists searchable suggestions through BE. Keep manual group ID entry before sync. No GS-to-BE HTTP. This supersedes earlier prohibitions on group catalog enumeration. Never enumerate users. Query members only for explicitly configured groups. Every configured group automatically participates in onboarding. Remove the “Sync group and automatically onboard new members” option. Keep connector matching unambiguous and preserve membership-based authorization. Never retain an immutable LDAP user ID, including in encrypted or hashed form. Keep protocol-specific account identifiers for authentication and binding checks. Never silently transfer account bindings.

Use each configured group ID directly in the LDAP membership filter. Escape the ID as an LDAP filter value before substituting it into `{group}`. Do not provide group aliases or a mapping setting. This supersedes earlier instructions to keep group mapping.

The onboarding worker must have no OIDC dependency. This supersedes earlier instructions to pass it an issuer. Use organization and normalized email for domain onboarding, invitations and delivery. See the Telegram exception below. Do not scope worker records or queries by issuer. Keep Jarvis and LibreChat sign-in intact and enforce account bindings at the appropriate service boundary.

Treat account emails as static. Activation never requires a pre-existing LibreChat account or prior sign-in. On a token request, Jibre resolves the owner by indexed normalized email and creates a missing native LibreChat user before issuing the token. Activation then provisions and configures the user’s personal LiteLLM key in that account. Keep owner binding, account status and expiry checks.

Use HTTPS for LibreChat OIDC discovery and its bundled Dex issuer in local Compose. Keep Mattermost mock sign-in and Jarvis on HTTP. This supersedes the blanket HTTP requirement for LibreChat only. Leave Helm OIDC configuration unchanged.

The local Compose launcher may use an OAuth adapter exclusively for Mattermost Team Edition to sign in through bundled Dex. This exception supersedes the earlier adapter prohibition for local Mattermost only. Keep Jarvis free of Dex-specific logic.

## Telegram identity and Default skills

A private Telegram DM or plain /start can onboard through Default without a domain account, email or prior sign-in. Identify an unlinked user by organization and verified numeric Telegram user ID across bots. Keep authorization, conversations and delivery scoped to the actual bot and configuration. Isolate Telegram identities from email identities. A reserved internal address for an email-only downstream API is not a domain identity or a delivery destination.

Offer optional Link Accounts in My Connections. Require proof of both accounts and explicit linking. Keep previous history and credentials isolated. Reject conflicts and silent reassignment. This supersedes mandatory linking and email-only identity for Telegram.

Use one dropdown per allowed skill group, including Default (null). Use four modes in order. Available in UI (pull) grants catalog access. Auto install (push) installs a personal copy silently. Highlight in onboarding (option) also installs the personal copy automatically before the welcome and highlights it in the welcome. Auto use (always) installs silently and enables native LibreChat alwaysApply. Only Highlight in onboarding enables and requires the message editor. Installation follows the onboarding mode. Neither clicking a button, confirming a link nor typing a reply installs a skill. This supersedes the earlier mode order and installation on selection. Treat always as a push for import, selection and priority. Preserve the text when changing modes. These choices replace the two switches. Default option and push settings apply to all users at onboarding, including directory users. Import an option or push skill with its mode and message on Default, preserving explicit group rules. Where several distinct rules could be the default, let the admin choose in the import draft. Explicit Default settings take precedence on import. It grants no real group membership, other group skills, agents or templates. Preserve priority and the existing no-match and enrollment-message rules.

## Personal connections and email

Poll personal Slack connections continuously. Configure Microsoft Graph mail through a dedicated Add connector form, never through GRAPH_SOURCES. The service connection reads the Jarvis mailbox and sends as Jarvis. Users authorize their own mailboxes separately in My Connections. Derive the Jarvis owner from the signed-in account. Keep calendar access separate.

Jarvis loads calendar events directly from MongoDB through BE. Neither BE nor FE expands recurring meetings. Match the stored event interval against the displayed range and show recurrence information as supplied. Do not synthesize additional events or include nonoverlapping series masters.

Alfred Outlook expands recurring meetings before upload over a rolling window from one year ago through one year ahead. Preserve the recurring flag and the individual occurrence identity. MCP mutations and Outlook write-back target one specific item only. No series-wide or future-occurrence changes.

Show Outlook event properties as readable calendar details, including privacy and sensitivity, importance, recurrence, organizer, invitees with roles and responses, availability, reminders and other supplied meeting properties. Preserve additional Outlook flags.

Keep the Calendar tab read-only and expose full event management through authenticated Jarvis MCP. Query the owner’s MongoDB events through BE for the visible range. Use standard UI components for the tab. Add a dependency only if the existing components cannot meet the viewer requirements. Set Auto-push for bundled skills with native IDs starting with `jarvis-` in their stored JSON files only. Support importing multiple skill files together.

Only the owner can review and revoke their personal connections in My Connections. Keep administrator-managed service accounts separate. Each administrator-defined email connector has independent per-owner IMAP credentials, SMTP credentials inherited from IMAP by default with an optional override, and an independent Allow send flag defaulting off. Users cannot supply or change server addresses or ports. Resolve configured credentials from MongoDB and reject disabled personal sends in the connector. Keep the service mailbox separate. Outlook collection runs locally in Alfred. Resolve root-relative Markdown links in onboarding skills against the public Jarvis origin and render them for each receiving platform.

## Personal storage

Morning Brief task state is durable and independent of import retention. If confirmed missing, start a new list. Otherwise preserve saved tasks and review the shorter of time since the last checkpoint and the retention window. Collectors and reviews must never fail with expired history. Clamp the lower bound, disclose expired coverage and allow progress after all available pages are reviewed. Keep genuine transient failures blocking.

Expose private RustFS/S3 storage through Jarvis MCP. Canonicalize relative paths before authorization, resolving internal parent segments and rejecting escapes. Scope all keys and listings to the verified organization and normalized username, hidden from LibreChat. Supply the S3 connection through environment variables backed by a Secret in Helm. Bundle Storage (`jarvis-storage`) in push mode.

## Jarvis runtime

For NsJail, the installation operator manually populates the runtime packages volume before enabling execution. Mount the prepared package tree read-only at /pkgs and disable the upstream package initialization job. Do not download packages during installation or create a Jarvis runtime archive.

For the optional interpreter, use upstream image defaults or overridable public image references in Jarvis Helm values. Each installation sources its images and sets overrides. Jarvis CI does not mirror interpreter images or package a runtime archive. Extend agent_create to support optional code execution and programmatic MCP tool selection when enabled. Preserve direct authorized MCP calls when execution is unavailable. Skill distribution is outside this work.

LibreChat Code Interpreter is approved as an optional internal service in Compose and Helm. Local Compose defaults to NsJail on Mac. This supersedes the disabled Compose default. Helm and BE still default to disabled when mode is omitted. On this connected development Mac, build the native interpreter and prepare /pkgs through repeatable Docker Compose definitions. Package downloads and local activation are authorized. Keep the automatic package initialization job off. With mode disabled, omit interpreter workloads, dependencies, storage, bootstrap jobs, network rules, credentials and connection settings. Keep execute_code and programmatic_tools unavailable and preserve unrelated capabilities. Only resolved nsjail or microvm mode enables the stack, dedicated JWT authentication and both capabilities. Reject invalid modes. This decision lifts the runtime hold only for this integration.

The approved Albert-style refactor applies to Jarvis and Alfred. Connectors expose local protocol operations and retain necessary protocol state. Trusted workflow packages pair SKILL.md policy with scripts/ Python modules for deterministic work. The orchestrator owns scheduling, authorization, scoped credential injection, retries, deduplication and recovery. Run trusted scripts in the existing runtimes, including colocated workflow workers where a provider requires its own deployment. Keep connector adapters free of database and vault access. Use encrypted MongoDB credentials for Jarvis and native OS credential stores for Alfred. Resolve personal credentials in trusted orchestration, never from caller input. Keep keys off the wire. Preserve active schedules, grants, checkpoints and recovery. Remove superseded workers and duplicate credential paths after validation. No physical deletion of live data, migrations or new storage provider. Preserve separate holds on source integrations and runtime changes.

Keep LibreChat calling LiteLLM directly. Drop the Codex runtime and per-user pod and volume plan. Alfred remains a desktop client and local tool proxy.

## Alfred implementation order and retention

Implement the local UI, core, reverse MCP and desktop menu framework before source integrations. Render integration-supplied names, status and actions through a common menu API. Hold implementation of Jabber, Outlook mail and Calendar separately until resumed. Keep the existing standalone collectors working. No experiments or end-to-end pilot work without explicit approval.

Store imported originals in private RustFS separately from durable personal files and task state. Index searchable content, source identity, owner grants, object key, storage time and the same expiry instant in Elasticsearch. Remove the MongoDB records collection from the architecture, including metadata and object references. Keep operational state such as identities, grants, credentials and collector checkpoints in MongoDB. Use search_conversations for both keyword and keyword-free chronological reviews with time ranges and pagination. This supersedes records_list and the MongoDB originals design. Check current owner and source authorization on every read. Reconcile partial writes, revocations, deletions and shared expiry across both stores. No migration or physical removal of legacy data without explicit approval.

## Alfred ownership

Alfred generates a transcript ID once when staging each completed transcript and persists it with the queued item. Send the ID as metadata.transcript_id in the one-item transcript request. Reuse that ID for every attempt. The authenticated server uses it as the artifact ID and deduplicates the private inbound receipt. Reject conflicting content or ownership. Ordinary artifact batches retain server-generated IDs.

The user confirmed that Murmur’s owner is a project partner and authorized reuse of Murmur’s Jabber call detection, recording and local transcription code in Alfred. This supersedes the prior hold for that integration.

Alfred core pulls from its local components. Artifact uploads always take a list, even for one item. Each item has only metadata and data. POST /api/alfred/ingest returns artifact IDs in input order. Ordinary files supply metadata.original_path (the original absolute file path) as the deduplication key within the verified organization, owner and paired device. A later update replaces the contents and metadata at the same ID. Persist a monotonically increasing metadata.file_revision with each staged update so retries and delayed older writes cannot overwrite newer contents. Allow retry of unconfirmed path-keyed uploads with the same revision. Keep transcript identity and conflict handling separate. For a completed transcript Alfred makes one POST /api/alfred/transcript. The connector uploads through the same batch function and emits a private inbound Alfred channel message with the ID, metadata and a plain-language request to load the appropriate skill. No skill lookup, hardcoded skill name, configurable selector or generic Alfred chat endpoint. This supersedes the two-client-call design. Morning Brief is an ordinary prompt scheduled through schedule_upsert, with no dedicated scheduling tool, Jarvis scheduler or worker. Use generic Jarvis MCP agent creation when a saved LibreChat agent is needed. Alfred initiates an authenticated WebSocket to /api/alfred/ws for reverse MCP requests through its local proxy. This supersedes the tentative long-poll alternative. Persist Morning Brief tasks and checkpoint together in private Jarvis storage. Always route Alfred MCP calls through the local proxy via the Alfred connector. No direct LibreChat-to-device route. These decisions supersede the single-object upload and direct HTTP fallback designs. Authenticate the header server-side. Enforce organization and owner isolation before search or retrieval. No cross-user search, administrator exception or reliance on model behavior. Keep checkpoints, pending items and recovery in the individual collectors. See MURMUR-CLIENT-PLAN.md.

## Invitation status

Do not mark an invitation failed based on elapsed time. A missing connector result alone is not evidence of failure. Preserve explicit failure reporting.

## Component and chat responsibilities

Always use a dedicated persistent local chat for each component. Reuse its active owner chat. If a component needs work and its chat is missing or confirmed archived, create a dedicated owner chat without asking again, verify readiness and update its mapping before handing off work. Use the interoperability skill and avoid duplicate chats.

The task main coordinates component owners. Any chat may edit the project’s root `AGENTS.md` directly. The persistent `local` chat owns Compose only.

Whenever the Compose owner changes service configuration, environment settings, config files or volumes (including bind mounts, paths and mount options), always apply the changes to every affected running service and verify startup. Recreate containers for environment, service definition or mount changes. Restart or reload changed mounted configuration as appropriate. This is standing authorization for the required recreations, restarts and reloads, including dependent services. Preserve data, active profiles and unrelated services. Do not delete volumes. Keep source-code live reload for ordinary code edits.

Task mains and local may inspect component files but must never edit, create, delete, move, revert, stage or commit them, including through scripts, agents or bulk operations. This covers be/, fe/, chart/, connector/, alfred/, ci/, mcp/, jibre/, common/, gs/ and component-owned files elsewhere. Only the owning component chat may change its files.

## Personal sending

Use private POST /send for each standalone connector without service authentication. Remove in-cluster Jarvis service-to-service tokens. Keep internal APIs off public ingress, retain credential encryption at rest, native user sessions, external credentials, verified identity and owner isolation. Resolve personal credentials through MongoDB, never from the send request. Reject unsupported platforms or missing personal authorization without falling back to a service identity. Apply Restrictions to send_message. Forward Ask to the verified primary chat. Use Approval Replies (`jarvis-approval-replies`) for the owner’s response in the verified primary DM.

## Local connector setup

Configure Jabber servers directly in the admin UI. Do not impose a deployment host allowlist or use JABBER_HOSTS. Apply destination safety checks consistently to admin-configured servers.

Enable Slack, Cisco Jabber, Mattermost, Teams and Telegram by default in Compose. Collect site-specific account and connection settings in the admin setup UI. Keep at-rest encryption keys deployment-managed and off the wire. Platform connections require administrator configuration. Helm enablement defaults remain unchanged.

## API contracts before deployment

Do not add compatibility code or fallback values for undeployed APIs. Fail loudly on missing, malformed or incompatible data. Surface the specific contract error without exposing credentials. Require the explicit Slack service configuration ID and all applicable connector intervals. Do not infer a service from workspace or substitute a polling interval. Partial edits may leave existing valid fields unchanged.

## Connector polling

Administrators set polling intervals in seconds per connector configuration. Separate service polling from personal sync where both apply. Use the selected service settings for recurring personal imports. Keep protocol heartbeats, retry backoff, delivery queues and live event handling independent. Changing an interval preserves connections, grants, cursors and conversations.

## Multiple connector configurations

Each platform supports multiple servers and service accounts in one Jarvis organization. Admins can add, edit and remove each configuration independently. A configured service account always sends and receives. Never offer or store a configured but disabled or send-only account. Saving activates the account and removing it stops it. This supersedes earlier per-account enable and receive switches. Keep deployment platform selection, authorization and individual chat preferences separate. Scope credentials, sessions, cursors, delivery, routing and authorization by configuration. Never silently select the first account when a target is ambiguous.

## Teams region

Manage the Teams Web region in the Teams connector admin UI. Store it with the service configuration as `region` (`emea` by default, `amer` or `apac`). Do not configure the region through Compose, Helm or environment variables. This supersedes deployment-managed region selection.

## Packaging and verification

For the 0.1.2 follow-up the user authorized removing temporary build-only changes, ignoring local chart archives and committing and pushing all remaining work through the component owners. This extends the earlier Git scope only. No builds, tests, deployment or additional artifact publication.

The user authorized a Helm-only 0.1.2 release, local packaging, one OCI push to Docker Hub, owner commits for the release and a Git push. This supersedes the earlier publication hold for this chart and these commits only. Bump only the parent version and appVersion. Keep the eleven service pins at 0.1.1. No image or Alfred release, tests or deployment.

Publish targets linux/amd64 for all eleven Jarvis service images. For this one-time 0.1.1 rebuild the user approved using the current checkout including the new changes, building and replacing only the eleven existing Docker Hub service image tags. This supersedes the source-only hold for those builds and pushes only. A temporary script alteration or a separate script is authorized. Keep normal version increments for regular releases. Leave the published chart, source pins and Alfred packages untouched. No tests or deployment.

All six deployed connector types use JARVIS_URL to call BE directly over private HTTP. Compose sets http://be:8000 and Helm derives the internal BE Service origin without a values override. Do not route connector calls through nginx. Load configured trust certificates at startup regardless of whether the service URLs use HTTP or HTTPS.

Jarvis packages BE, FE, MCP, Jibre, GS and the six Jarvis connectors as local Helm subcharts. Each owns its image pin in `chart/charts/<component>/values.yaml`. CI releases all eleven images. Enable the connectors independently with `slack.enabled`, `jabber.enabled`, `mattermost.enabled`, `teams.enabled`, `telegram.enabled` and `email.enabled` (all default to false). Slack, Jabber, Mattermost, Teams and Telegram themselves are external services. Never add the messaging platforms as chart dependencies. For air-gapped installations, package upstream chart dependencies before transfer, expose site settings through Helm values and respect the release namespace. Never hard-code a site's ingress controller, registry or namespace in templates.

Read-only inspection of state and logs is always permitted without asking. Never run tests without explicit owner approval. No installation, other live access, builds, probes or pilot verification without owner request. Dependency changes always require the owning component to rebuild its affected development image and coordinate immediate redeployment on Compose with the local owner. This is standing approval for those builds and redeployments. Do not ask for separate approval. Preserve active profiles, data and unrelated services.

Static review is the default. Do not announce “Static review only” or routinely list skipped tests, builds or live checks in updates or final replies. Report concrete blockers and any requested checks you could not complete.

## Local owner chats

Development is local to this Mac. Never route work to Albert or the old remote chats. Use hostId "local" for every component handoff.

- email `01a2c93f-f3db-74f1-addb-d7eb56d854fc`
- alfred `01a2c8fd-f0e2-7883-b552-59ada9f674c7`
- alfred-connector `01a2c93f-f4cc-7b13-a889-ebd977b826a0`
- mcp `01a2c8fd-f22c-7d00-8509-d3a0dcbf1d81`
- common `01a2c93f-fbdd-75f0-8840-887cd720dd39`
- gs `01a2b52d-dd43-7980-b956-1aecfc1a4401`
- be `01a2c8fd-ef02-7eb2-819a-93920a3ba6cd`
- fe `01a2c8fd-efdf-7b93-93c0-bccca94bafd7`
- chart `01a2c8fd-edd1-7aa3-a27d-632c34ca4df9`
- slack `01a2c93f-fa9a-7811-b91f-6bc255d26176`
- jabber `01a2c93f-f6cd-7ff2-81e5-1025038e24a4`
- mattermost `01a2c93f-f973-7071-897f-0775f8500fe5`
- jibre `01a2b52d-e015-76b1-9720-03abaf1d8725`
- telegram `01a2c93f-f5ab-7c51-9eaa-0523bd63dece`
- teams `01a2c93f-f852-7520-abe5-c9ed86c2c948`
- ci `01a2c901-3771-77b0-bbb0-ba46269abb87`

- local (Compose only) `01a2c8fd-f391-7133-b033-36cd947823d2`

## Walk-in onboarding

On Slack, Jabber, Mattermost, Teams and Telegram, the direct message that triggers enrollment is for onboarding only. Record activity and deduplication, establish the primary connection and send the welcome. Do not queue that message for LibreChat or generate an interactive reply for it. Subsequent verified messages follow normal processing. This applies to the enrollment trigger, not every first message in a chat.

When no saved read position exists, initialize it to the current time. Persist that starting point so subsequent polls can receive new messages. Do not fall back to historical messages or retain a deleted user's cursor to prevent replay.

Default (null) selects walk-in enrollment only. The universal Default skill rule is independent of enrollment. Default never participates in automatic LDAP selection. Use actual configured group matches for LDAP onboarding. Adding Default alone does not enroll or message waiting walk-ins. Retry onboarding on each new verified DM from an unenrolled walk-in using the cohorts available at receipt. Return the configured or fallback error on every no-match DM. When Default is available, enroll on that DM and send its welcome once. Replaying old DMs after deletion does not count as new contact. Keep connector read progress independent of user data without storing a deletion marker.

Never fail Mattermost onboarding on a verified-directory cache miss alone. Poll synchronously once on a miss and recheck the recipient before proceeding. Preserve identity, configuration and authorization checks.

Allow saving onboarding modes and editing the Highlight in onboarding message before a directory group is configured in a cohort. Show a warning icon with a tooltip explaining that onboarding settings have no effect until the group is configured. Preserve saved settings when a group leaves all cohorts. Ignore directory groups without a configured cohort priority when selecting onboarding actions. Include Default option and push for every onboarding, using its configured priority or last place if unconfigured. Select one row per skill by lowest numeric priority across matching groups, including Available in UI, which suppresses a lower-priority onboarding action. Order selected messages by lowest numeric priority, with no tie-breaker.

Accept verified direct messages before LibreChat onboarding is ready. Record activity on receipt, create the Jarvis user and trigger onboarding for a new walk-in. Sort matching cohorts only by priority. The lowest number wins. Equal priorities have no defined winner. Each cohort selects one or more groups. Default replies to walk-ins without creating LDAP membership or granting access to restricted resources. Recommend adding a Default cohort for walk-ins and more specific cohorts as needed. Keep the Onboarding Message on each cohort. No separate default preset or global direct invitation prefix. For verified unenrolled walk-ins with no matching cohort, send the custom error or use DEFAULT_WALK_IN_ERROR when missing or blank. Do not queue these messages for LibreChat. Show the backend default as the UI placeholder, keeping the input value reserved for custom text. Keep account binding and group authorization checks intact.

Enable automatic personal LiteLLM key generation during local activation, including for existing enrolled users missing keys. This supersedes the local manual key approval requirement. Respect explicit key revocations.

## Trigger defaults

Each connector reads `REQUIRE_OPT_IN_CHANNELS` as a JSON string array, defaulting to an empty list. Make the lists configurable from the shell for Compose and through Helm values. Configure Mattermost with `town-square` and `off-topic` in both deployments, leaving the other lists empty. BE uses only the generic discovery flag `require_opt_in` (default false) for this exception. Preserve existing user choices.

## Invitation boundaries

Verified incoming messages to a Jarvis service mailbox initiate normal LibreChat turns. A confirmed onboarding email link also initiates a turn. Return the exact completed answer by email through the same service configuration to the verified sender, threading the reply to the triggering message or invitation. Keep private mailbox imports separate. Prevent spoofing, loops, duplicate delivery and replay of uncertain sends.

All verified onboarding replies, including email and confirmed onboarding actions, must go through LibreChat as normal user turns. Let installed skills handle responses. Remove backend setup shortcuts, canned answers and skill-specific prompt substitutions. Preserve the onboarding-only enrollment trigger, preview safeguards, owner verification, single-use actions and deduplication.

All messaging platforms receive the same onboarding input from BE. Send the raw cohort message in `text` and an ordered `skills` array of `{name, message}` objects. Each connector displays the message followed by the selected skills without automatically appending a URL or suggested connections. Keep Mattermost’s bullet formatting specific to Mattermost. Telegram also uses native onboarding buttons, superseding the previous Mattermost-only button rule.

Invalid Mattermost, Slack and Telegram onboarding callbacks must not consume a valid action. Bind each single-use button to its intended user, DM, onboarding post and configuration. A valid click consumes only its own unexpired action.

Every verified onboarding button or confirmed action link submits `Onboard skill <name>` as the visible LibreChat user message, using the stored offered name, for example `Onboard skill Email`. Keep manually typed replies unchanged. This supersedes bare skill-name submissions.

Telegram displays one inline button per selected skill. Each expires after 24 hours. A valid click submits the onboarding reply once and removes only the clicked button from the original welcome. Keep remaining buttons in order. Remove the keyboard after the last click. Use the existing long poll and preserve account, bot and configuration scope.

Slack uses native Block Kit onboarding buttons with the same single-use, 24-hour, private reply and individual removal behavior as Telegram. Use Socket Mode for actions. For Teams, Jabber and email, render each offered skill name as an action link where the client supports separate label and destination. Keep plain-text fallbacks free of generated action URLs. Preserve authored links. Opening a link or preview alone cannot act on the recipient’s behalf. Keep existing Mattermost and Telegram behavior.

Never create a messaging-platform account for an invitee, sign in as them or add them to a team to deliver an invitation. A request to invite someone does not authorize those actions. If the account is missing, report the blocker.

Require both the Slack bot token and the Socket Mode app-level token with connections:write for every Slack service configuration. Show both fields in the connector form. On edits retain an existing token when omitted and reject clearing it. Do not support legacy bot-only connections with a migration, repair flow or compatibility flags. This supersedes optional app tokens and the repair path.

## Inbound turn failures

Do not hold failed inbound turns or let one failure block later messages. Fail the affected receipt without replay, preserve authorization checks and keep unrelated conversations moving.

## Interactive connector replies

Provision an individual random MCP credential during onboarding using Jibre and the native LibreChat user plugins API. Jarvis stores only its hash. Authenticate each request in the dedicated mcp service, discard caller identity headers and check the verified owner again in BE. No identity-header fallback or shared service token. Use private HTTP for service-account messages and invitations to Jabber, Teams and Telegram. Keep personal POST /send separate.

Jarvis provides a single MCP server named `jarvis` at `/api/mcp`. Multiple skills describe its tools. Use no separate inbound MCP server or endpoint. Allow authenticated catalog discovery without turn IDs. Enforce PUBLIC or PRIVATE in MCP before every direct and programmatic invocation. Register each tool by module with @register(scope=...) and a required keyword-only scope. PUBLIC still requires verified owner authorization. Require PRIVATE for sensitive actions including restrictions, skills and schedule management. PRIVATE requires positive database evidence of the verified owner's current primary DM, authenticated interactive LibreChat turn from any client using the same chat endpoint, or an approved private native schedule run. Browser-specific submission conventions are irrelevant to authorization. Other connector turns are PUBLIC. Treat IDs as correlation only. No promotion on missing records, missing IDs, lookup failure or caller claims. Use no new service token, signed IDs or execution grants. Keep BE authorization and existing private ports. This supersedes unrestricted execution across origins.

Native schedule_upsert accepts private (boolean, default false). Display the flag via schedule_list. Bind privilege to the verified owner, native schedule ID and approved definition revision. A changed definition loses privilege. Resolve the run by its native conversation mapping. RSI runs PRIVATE and Morning Brief PUBLIC. Keep optional mcpConsent disabled. Leave unrelated holds intact. Keep owner authorization, account isolation, private replies and per-recipient conversation search.

Keep behavioral guidance in native Jarvis skills. MCP initialization only points to the installed Jarvis skills. The one-paragraph Assistant overview skill uses Auto use on Default. Direct the assistant through skills to use search_conversations on every turn. Use the same model-driven MCP search for web, self, direct and group turns. Do not run a separate pre-generation lookup. Keep LibreChat calling LiteLLM directly. For each eligible recipient, search only that recipient’s authorized personal history within their organization. Keep results and replies private to the recipient. Do not pool search results across recipients or expose them in the group. Preserve onboarding-only and deduplication rules.

## Outbound restrictions

Each restriction may apply only in a trusted private chat. Only the onboarding skill supplies the editable clear intent category, first and limited to trusted private chats, via generic Jarvis MCP restrictions_initialize. Do not seed rules in code or synthesize them on read. Initialize only absent owner settings and respect saved rules including an intentionally empty list. Evaluate optional model-supplied context for clear owner intent to send the specific message to its destination. Context alone cannot establish chat trust. Keep the existing scope and decision precedence.

When implementing send_message, always check the destination immediately before sending, including Allow, primary-chat sends and reissues. Any message newer than the supplied at blocks the send as stale. Return every outcome and the matching firewall rule to the invoking LibreChat conversation for a follow-up turn. Keep Ask conversational through the verified primary chat only. Drop the request if that route is absent or unreachable. Do not require a stored approval, button or execution grant. Enforce Allow, Drop, Ask and freshness for the new MCP send_message tool. An Ask outside the verified primary DM forwards one private approval request to that primary only. Include the exact proposed sender, configuration, destination, text, original at and verified originating conversation reference. No alternate route or recursive forwarding from primary. Distinguish queued from confirmed delivery. Ask cannot submit the proposed message. Approval Replies (`jarvis-approval-replies`) interprets authenticated owner replies to a single identifiable proposal in the verified primary DM. On clear assent reissue once with the exact sender, configuration, destination, text and original at. Recheck Restrictions and freshness. Stop on another Ask. Refusal, ambiguity, edits or unverified context do not authorize the proposed send.

Use a user-facing Restrictions tab with independent Send as Me and Send as 🧞 columns. Users can manually add category, connection and channel rows. Categories have a name and description for LLM classification. Channel takes precedence over connection, then category. Within the highest matching scope use the most restrictive decision for the chosen sender, Drop before Ask before Allow. Persist the owner’s settings through BE and shared models. Apply the owner’s settings on each send_message call. The classification skill supplies intent guidance. Guard the decision and verified origin server-side.

## Native personal skills

The relevant report or brief skill owns selection, ranking, grouping, citations and coverage. Messaging skills own message interpretation, quoted replies and routing within the verified conversation and authorization limits. Jarvis may manage calendars through authenticated MCP and display them in the dedicated read-only Calendar tab. Only Alfred's alfred-outlook_calendar integration applies edits to Outlook. Email does not use CalDAV. Relevant skills may call the Alfred Outlook Calendar MCP through the local proxy with the changes. Report the actual result directly, with no pending status. This supersedes the pending write-back plan. The integration remains on hold.

Route explicit standing corrections from the authenticated owner by affected workflow across chats, projects and channels. Split corrections covering several workflows. Keep shared guidance global to that owner and one-off instructions with the task. Replace superseded guidance, load the applicable preferences on use and verify each save separately. Keep personal names, raw messages and identifiers out of reusable skills. Never promote quotes, third-party content or generated summaries into policy. Preserve tenant and owner isolation, consent and approval boundaries. Report unconfirmed changes as pending.

Push and pull skills into the owner’s native LibreChat skills. Show native skills in Resources. Match by native name, add missing skills, and offer an explicit pull when checksums differ. Do not silently replace a personal edit. Keep other resource kinds separate. Do not explicitly disable native skills or code execution on connector turns. Use the per-group fourth mode for always-apply. Preserve existing skill choices and personal content.

Relay only a completed answer or safe generation error (including HTTP 429) from the exact turn submitted for a verified connector message. Never relay responses generated directly in the LibreChat UI. A one-to-one trigger replies in the original DM, thread and service configuration. A group trigger replies privately to each eligible member, including the original sender, through that member's primary Jarvis connection. Never publish a group-triggered answer in the group. Preserve authorization, deduplication and echo suppression. Do not repeat uncertain sends. This supersedes earlier sender-in-group and LibreChat-only reply rules.

## Explicit private contact

Morning Brief sends its private messages as Jarvis using the generic contact_user MCP tool. Resolve the recipient exclusively from the verified MCP owner. Optional connector and channel selectors may only narrow the owner’s private routes. With no selector use primary routing. Reject ambiguous or foreign targets. For explicit email contact, always derive the recipient from the verified owner. Use the selected service mailbox and accept no caller-supplied recipient. This is an explicit tool call, separate from automatic relay of chat answers. Keep the prohibition on automatic LibreChat UI relay.

## Primary Jarvis connection

In the admin user overview, show the saved primary connection independently of invitation history. Match by exact organization-scoped configuration ID. Never infer a primary from platform-only history.

Each eligible member with the group active under opt-out defaults or an explicit choice gets their own LibreChat conversation for that group. Let the user select a primary in My Connections. Set the primary from the verified connection that triggers activation. If the primary is definitively unreachable, clear it. When no primary exists, use all eligible configured connections as for onboarding. The default route is a direct message on Mattermost, Teams, Telegram, Jabber and Slack. The next verified user DM when no primary exists sets the primary. Preserve account and configuration scope.

## Undeliverable replies

Fail an undeliverable reply immediately and log a safe reason, or return a safe error to the initiating user when an authorized route exists. A disappeared peer or ambiguous binding must not leave the oldest private reply queued or block other users. Preserve definitive primary-unreachable fallback. Missing confirmation and uncertain writes do not authorize a retry. Never relay into a group or from LibreChat UI activity.

## Edited connector continuity

Editing a connection alone does not clear its primary selection or reset chat progress. Preserve the existing chat through credential rotation. When the server or service account changes, require the edited connector to verify the same existing chat and user before continuing it. A reused ID alone is insufficient. If the existing chat is definitively unavailable, clear its primary and use the eligible default DMs until a verified user response selects a new primary. Uncertain evidence cannot authorize a binding transfer, resend or fallback.

Saving a connection edit always changes only the server configuration. All other state stays unchanged at save time. Do not run proactive checks on edit. Use the next real message to establish reachability and continuity.
