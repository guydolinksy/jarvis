# Jarvis component coordination

Read JARVIS-SERVER-PLAN.md. Component names and directories are be, fe, chart, slack, jabber, mattermost, teams, jibre, common, gs and ci. Work in your own directory. Each component owns its container build definition and configuration documentation. Coordinate shared contracts early.

## Standalone Jibre

Jibre runs separately with direct MongoDB access and exposes only POST /v1/token. The request body contains only email. Return a native LibreChat access JWT in access_token with expires_in 60 and owner_id. The token is reusable until expiry, exactly 60 seconds after issuance. No grant storage, redemption or proxy endpoints. BE and onboarding use the bearer directly against native LibreChat APIs after checking the expected owner. Only Jibre and LibreChat hold the access-token signing secret. Keep refresh and encryption secrets in LibreChat. Keep LibreChat stock without hooks, preloads, private listeners or Jarvis code mounts. This supersedes earlier single-use and proxy designs.

## User deletion

Delete users synchronously from Jarvis only. Return success only after Jarvis cleanup completes. Never queue deletion or return a pending state. Remove the user's stored LibreChat IDs and mappings from Jarvis. Leave LibreChat entirely untouched, including accounts, conversations and files. This supersedes earlier guidance to include LibreChat in user deletion or defer cleanup.
Do not store or consult a user deletion marker. A deleted person still in a configured LDAP group is eligible for fresh discovery and onboarding on the next sync.

## LDAP user identity

GS must have no OIDC dependency whatsoever. Use only organization and normalized email for LDAP user identity, and organization and group ID for the directory catalog and cohort group references. Do not pass an issuer, sign-in Secret or LDAP subject attribute to GS. OIDC remains required for Jarvis and LibreChat sign-in only, with an explicit provider in Helm.

Use organization and normalized email as the internal user identity. Trim whitespace and casefold addresses. Trust the email on the authenticated user object for sign-in without requiring an LDAP match, a GS record, a preset or an email verification flag. GS discovers all available LDAP group names and IDs, even before any groups are configured, and publishes the organization-scoped catalog to MongoDB. BE reads MongoDB and FE cohort editor lists searchable suggestions through BE. Keep manual group ID entry before sync. No GS-to-BE HTTP. This supersedes earlier prohibitions on group catalog enumeration. Never enumerate users. Query members only for explicitly configured groups. Every configured group automatically participates in onboarding. Remove the “Sync group and automatically onboard new members” option. Keep connector matching unambiguous and preserve membership-based authorization. Never retain an immutable LDAP user ID, including in encrypted or hashed form. Keep protocol-specific account identifiers for authentication and binding checks. Never silently transfer account bindings.

Use each configured group ID directly in the LDAP membership filter. Escape the ID as an LDAP filter value before substituting it into `{group}`. Do not provide group aliases or a mapping setting. This supersedes earlier instructions to keep group mapping.

The onboarding worker must have no OIDC dependency. This supersedes earlier instructions to pass it an issuer. Use organization and normalized email for onboarding, invitations and delivery. Do not scope worker records or queries by issuer. Keep Jarvis and LibreChat sign-in intact and enforce account bindings at the appropriate service boundary.

Treat account emails as static. Activation never requires a pre-existing LibreChat account or prior sign-in. On a token request, Jibre resolves the owner by indexed normalized email and creates a missing native LibreChat user before issuing the token. Activation then provisions and configures the user’s personal LiteLLM key in that account. Keep owner binding, account status and expiry checks.

Use HTTPS for LibreChat OIDC discovery and its bundled Dex issuer in local Compose. Keep Mattermost mock sign-in and Jarvis on HTTP. This supersedes the blanket HTTP requirement for LibreChat only. Leave Helm OIDC configuration unchanged.

The local Compose launcher may use an OAuth adapter exclusively for Mattermost Team Edition to sign in through bundled Dex. This exception supersedes the earlier adapter prohibition for local Mattermost only. Keep Jarvis free of Dex-specific logic.

## Invitation status

Do not mark an invitation failed based on elapsed time. A missing connector result alone is not evidence of failure. Preserve explicit failure reporting.

## Component and chat responsibilities

Always use a dedicated persistent local chat for each component. Reuse its active owner chat. If a component needs work and its chat is missing or confirmed archived, create a dedicated owner chat without asking again, verify readiness and update its mapping before handing off work. Use the interoperability skill and avoid duplicate chats.

The task main coordinates component owners. Any chat may edit the project’s root `AGENTS.md` directly. The persistent `local` chat owns Compose only.

Whenever the Compose owner changes service configuration, environment settings, config files or volumes (including bind mounts, paths and mount options), always apply the changes to every affected running service and verify startup. Recreate containers for environment, service definition or mount changes. Restart or reload changed mounted configuration as appropriate. This is standing authorization for the required recreations, restarts and reloads, including dependent services. Preserve data, active profiles and unrelated services. Do not delete volumes. Keep source-code live reload for ordinary code edits.

Task mains and local may inspect component files but must never edit, create, delete, move, revert, stage or commit them, including through scripts, agents or bulk operations. This covers be/, fe/, chart/, slack/, jabber/, mattermost/, teams/, ci/, jibre/, common/, gs/ and component-owned files elsewhere. Only the owning component chat may change its files.

## Local connector setup

Configure Jabber servers directly in the admin UI. Do not impose a deployment host allowlist or use JABBER_HOSTS. Apply destination safety checks consistently to admin-configured servers.

Enable Slack, Cisco Jabber, Mattermost and Teams by default in Compose. Collect site-specific account and connection settings in the admin setup UI. Keep service credentials for internal communication deployment-managed. Platform connections require administrator configuration. Helm enablement defaults remain unchanged.

## Multiple connector configurations

Each platform supports multiple servers and service accounts in one Jarvis organization. Admins can add, edit and remove each configuration independently. A configured service account always sends and receives. Never offer or store a configured but disabled or send-only account. Saving activates the account and removing it stops it. This supersedes earlier per-account enable and receive switches. Keep deployment platform selection, authorization and individual chat preferences separate. Scope credentials, sessions, cursors, delivery, routing and authorization by configuration. Never silently select the first account when a target is ambiguous.

## Teams region

Manage the Teams Web region in the Teams connector admin UI. Store it with the service configuration as `region` (`emea` by default, `amer` or `apac`). Do not configure the region through Compose, Helm or environment variables. This supersedes deployment-managed region selection.

## Packaging and verification

All four connectors use JARVIS_URL to call BE directly over private HTTP. Compose sets http://be:8000 and Helm derives the internal BE Service origin without a values override. Do not route connector calls through nginx. Load configured trust certificates at startup regardless of whether the service URLs use HTTP or HTTPS.

Jarvis packages BE, FE, Jibre, GS and the four Jarvis connectors as local Helm subcharts. Each owns its image pin in `chart/charts/<component>/values.yaml`. CI releases all eight images. Enable the connectors independently with `slack.enabled`, `jabber.enabled`, `mattermost.enabled` and `teams.enabled` (all default to false). Slack, Jabber, Mattermost and Teams themselves are external services. Never add the messaging platforms as chart dependencies. For air-gapped installations, package upstream chart dependencies before transfer, expose site settings through Helm values and respect the release namespace. Never hard-code a site's ingress controller, registry or namespace in templates.

Read-only inspection of state and logs is always permitted without asking. Never run tests without explicit owner approval. No installation, other live access, builds, probes or pilot verification without owner request. Dependency changes always require the owning component to rebuild its affected development image and coordinate immediate redeployment on Compose with the local owner. This is standing approval for those builds and redeployments. Do not ask for separate approval. Preserve active profiles, data and unrelated services.

Static review is the default. Do not announce “Static review only” or routinely list skipped tests, builds or live checks in updates or final replies. Report concrete blockers and any requested checks you could not complete.

## Local owner chats

Development is local to this Mac. Never route work to Albert or the old remote chats. Use hostId "local" for every component handoff.

- common `01a29a68-3459-7832-b169-6fa7f0bc6b56`
- gs `01a29a05-d2e0-76f0-a9e8-2738e7f748e3`
- be `01a29d11-64fe-7d83-a92a-23f5f9404c05`
- fe `01a29d11-5ee0-7343-b58d-b4629039edac`
- chart `01a29a05-d8b9-7161-87c1-eec825c4719a`
- slack `01a29d11-6211-7351-b040-ae2ff1e8de61`
- jabber `01a29b0d-e5f6-7501-80d1-55e2c59f599c`
- mattermost `01a29a66-4420-7e92-99ee-2991024b92c8`
- jibre `01a29a05-da43-7802-ba45-a856adcb1052`
- teams `01a29a66-4855-74f2-bbdf-4de9e022579c`
- ci `01a29a05-e740-7332-9357-c8bd73b43a7a`

- local (Compose only) `01a29a03-299e-7380-87bd-6c0125fd1e6c`

## Walk-in onboarding

On Slack, Jabber, Mattermost and Teams, the direct message that triggers enrollment is for onboarding only. Record activity and deduplication, establish the primary connection and send the welcome. Do not queue that message for LibreChat or generate an interactive reply for it. Subsequent verified messages follow normal processing. This applies to the enrollment trigger, not every first message in a chat.

When no saved read position exists, initialize it to the current time. Persist that starting point so subsequent polls can receive new messages. Do not fall back to historical messages or retain a deleted user's cursor to prevent replay.

Default (null) is for walk-in replies only. It does not match everyone or participate in automatic LDAP selection. Use actual configured group matches for LDAP onboarding. Adding Default alone does not enroll or message waiting walk-ins. Retry onboarding on each new verified DM from an unenrolled walk-in using the cohorts available at receipt. Return the configured or fallback error on every no-match DM. When Default is available, enroll on that DM and send its welcome once. Replaying old DMs after deletion does not count as new contact. Keep connector read progress independent of user data without storing a deletion marker.

Never fail Mattermost onboarding on a verified-directory cache miss alone. Poll synchronously once on a miss and recheck the recipient before proceeding. Preserve identity, configuration and authorization checks.

Allow saving Show in onboarding and editing the message before a group is configured in a cohort. Show a warning icon with a tooltip explaining that these settings have no effect until the group is configured for onboarding. Preserve saved settings when a group leaves all cohorts. Ignore groups without a configured cohort priority when selecting skill messages. Choose one message per skill and order selected messages by lowest numeric priority, with no tie-breaker.

Accept verified direct messages before LibreChat onboarding is ready. Record activity on receipt, create the Jarvis user and trigger onboarding for a new walk-in. Sort matching cohorts only by priority. The lowest number wins. Equal priorities have no defined winner. Each cohort selects one or more groups. Default replies to walk-ins without creating LDAP membership or granting access. Recommend adding a Default cohort for walk-ins and more specific cohorts as needed. Keep the Onboarding Message on each cohort. No separate default preset or global direct invitation prefix. For verified unenrolled walk-ins with no matching cohort, send the custom error or use DEFAULT_WALK_IN_ERROR when missing or blank. Do not queue these messages for LibreChat. Show the backend default as the UI placeholder, keeping the input value reserved for custom text. Keep account binding and group authorization checks intact.

Enable automatic personal LiteLLM key generation during local activation, including for existing enrolled users missing keys. This supersedes the local manual key approval requirement. Respect explicit key revocations.

## Trigger defaults

Each connector reads `REQUIRE_OPT_IN_CHANNELS` as a JSON string array, defaulting to an empty list. Make the lists configurable from the shell for Compose and through Helm values. Configure Mattermost with `town-square` and `off-topic` in both deployments, leaving the other lists empty. BE uses only the generic discovery flag `require_opt_in` (default false) for this exception. Preserve existing user choices.

## Invitation boundaries

All messaging platforms receive the same onboarding input from BE. Send the raw cohort message in `text` and an ordered `skills` array of `{name, message}` objects. Each connector displays the message followed by the selected skills without automatically appending a URL or suggested connections. Keep Mattermost’s bullet formatting and native button behavior specific to Mattermost.

Invalid Mattermost onboarding callbacks must not consume a valid action. Bind each single-use button to its intended user, DM, onboarding post and configuration. A valid click consumes only its own unexpired action.

Never create a messaging-platform account for an invitee, sign in as them or add them to a team to deliver an invitation. A request to invite someone does not authorize those actions. If the account is missing, report the blocker.

## Inbound turn failures

Do not hold failed inbound turns or let one failure block later messages. Fail the affected receipt without replay, preserve authorization checks and keep unrelated conversations moving.

## Interactive connector replies

Relay only a completed answer or safe generation error (including HTTP 429) from the exact turn submitted for a verified connector message. Never relay responses generated directly in the LibreChat UI. A one-to-one trigger replies in the original DM, thread and service configuration. A group trigger replies privately to each eligible member, including the original sender, through that member's primary Jarvis connection. Never publish a group-triggered answer in the group. Preserve authorization, deduplication and echo suppression. Do not repeat uncertain sends. This supersedes earlier sender-in-group and LibreChat-only reply rules.

## Primary Jarvis connection

In the admin user overview, show the saved primary connection independently of invitation history. Match by exact organization-scoped configuration ID. Never infer a primary from platform-only history.

Each eligible member with the group active under opt-out defaults or an explicit choice gets their own LibreChat conversation for that group. Let the user select a primary in My Connections. Set the primary from the verified connection that triggers activation. If the primary is definitively unreachable, clear it. When no primary exists, use all eligible configured connections as for onboarding. The default route is a direct message on Mattermost, Teams, Jabber and Slack. The next verified user DM when no primary exists sets the primary. Preserve account and configuration scope.

## Undeliverable replies

Fail an undeliverable reply immediately and log a safe reason, or return a safe error to the initiating user when an authorized route exists. A disappeared peer or ambiguous binding must not leave the oldest private reply queued or block other users. Preserve definitive primary-unreachable fallback. Missing confirmation and uncertain writes do not authorize a retry. Never relay into a group or from LibreChat UI activity.

## Edited connector continuity

Editing a connection alone does not clear its primary selection or reset chat progress. Preserve the existing chat through credential rotation. When the server or service account changes, require the edited connector to verify the same existing chat and user before continuing it. A reused ID alone is insufficient. If the existing chat is definitively unavailable, clear its primary and use the eligible default DMs until a verified user response selects a new primary. Uncertain evidence cannot authorize a binding transfer, resend or fallback.

Saving a connection edit always changes only the server configuration. All other state stays unchanged at save time. Do not run proactive checks on edit. Use the next real message to establish reachability and continuity.
