# Group onboarding and personal mining

## Overview and repeat onboarding

Search **Overview** to narrow the user table. Counts reflect everyone matching
the search, across all pages. Select one indicator to filter the rows.

| Indicator | People included |
| --- | --- |
| Total | Everyone matching the search |
| Active (7d) | Last active within the past seven days |
| Inactive | Previously active, with last activity more than seven days ago |
| Invited | Never active |
| Walk-in | Contacted Jarvis without matching an enabled onboarding group |

Activity records sign-ins and verified inbound messages. Earlier activity
was not backfilled, so existing users can appear as Invited until their next
recorded interaction. Walk-in can overlap with an activity category. Each row shows the person's
name and last activity. Hover over a row or focus its message button to
onboard one person again. For a batch, select the people and choose
**Onboard again** in the floating action bar.

Automatic and repeat onboarding use the first enabled matching preset in
priority order. A person with no matching preset needs a matching rule or
a separate first-time manual enrollment. Jarvis sends a direct welcome via
each service the administrator enabled in **Settings** where the recipient
has a verified identity. The user's personal connections and previous chats
do not determine which services send a welcome. A queued request does not
confirm delivery.

## Initial defaults

On the **Group onboarding** page, select a discovered directory group, enter
a prompt and choose any connections to suggest in the welcome message.
Lower priority numbers run first. Ties use ascending group ID. The first
enabled match supplies defaults once. For **Onboard one user**, select a
verified person and copy any preset, including one paused for automatic
discovery. This works without membership in that directory group.

Each verified organization, issuer and subject has one enrollment. MongoDB
stores the copied prompt, account verification and conversation binding.
Only the OpenTelemetry `preset.applied` event records which preset was used.
Subsequent changes to the onboarding group leave the copied defaults,
message routing and history intact. The [resource library](resource-library.md)
checks current group access separately for each shared item request.
Every active onboarded account sees the same supported integrations.
Each person still authorizes their own data. The separate administrator
check uses the signed identity assertion.

## Discovery and activation

The onboarding Deployment runs `python -m jarvis onboarding`. Enable SCIM
with `oidc.scimManaged` and grant read access to paginated Users and Groups
and their direct members. Match active users by SCIM externalId equal to
OIDC sub. Otherwise discover groups and users on verified Jarvis sign-in.
In sign-in mode a new preset applies on the next matching login. The **Verified user** picker is for first enrollment only. It excludes
people already enrolled and people whose verification has expired. If it is
empty, check directory sync or sign in again to refresh login-based discovery.
Use **Overview** for repeat onboarding. Login-based discovery observes only
the people who sign in. Use directory sync to find members before first login.
The worker waits for one matching LibreChat identity. Revalidation checks
the account itself independently of any group. Inactive accounts lose
access and stale directory data expires after three polling intervals.

Grant both API and worker access to `people`, `discovered_groups`,
`enrollments`, `groups` and `onboarding` in Jarvis. The worker also needs
index creation and access to LibreChat users, conversations and messages.
Before upgrading, back up the databases and stop old workers. Store all monitored memberships in MongoDB before choosing a preset,
including memberships beyond the first match. Reuse an existing welcome chat
only after verifying its owner and tenant. Historical chat content is retained.

The chart renders a nonsecret LibreChat ConfigMap named by `librechat.librechat.existingConfigYaml`. The `jarvis` Streamable HTTP MCP server uses the private backend Service origin plus `/api/mcp`. LibreChat supplies the service token from its environment and identifies the signed-in user via `X-Jarvis-User`. Preserve Authorization and the user header at the gateway, suppress request body and header logging and route the entire /api prefix to BE. Use `chatConfig` for additional LibreChat settings. Restart LibreChat after changing this mounted file or rotating its token. Allow the Jarvis origin through any MCP destination restrictions and provision the site CA in LibreChat. Keep scheduled chats opt-in and require explicit unattended authorization.

For optional personal mining on Slack and Mattermost, users follow the onboarding link to a signed-in Jarvis form to submit credentials. Never paste platform secrets into conversations or model prompts. Jarvis encrypts them in MongoDB. The MCP tools initiate setup and queue mining for the linked user. Group prompts, user mappings, account credentials, source scopes and checkpoints stay out of Helm values.

[Back to the deployment overview](../README.md#deployment)
