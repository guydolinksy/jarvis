# Cohorts and personal mining

## Delete a user

In **Overview**, select the delete action on a user’s row. Review their name
and ID, type `DELETE` and confirm. Only administrators can do this. They cannot
delete themselves. Jarvis reports success once it has removed the user’s
Jarvis records, search data and stored LibreChat mappings. LibreChat accounts,
conversations and files stay intact, as do external accounts and shared data.

Deletion does not exclude anyone from directory sync. If the person still
belongs to a configured LDAP group, the next sync can rediscover them and
start fresh onboarding. To prevent that, remove them from all configured
groups in LDAP before deleting them in Jarvis.
For walk-ins, only a new direct message can restart automatic onboarding.
Previously processed messages do not count as new contact.

## Overview and repeat onboarding

Search **Overview** to narrow the user table. Counts reflect everyone matching
the search, across all pages. Select any status to filter the table.
Select the same status again to return to **Total** while keeping the search text.

| Indicator | People included |
| --- | --- |
| Total | Everyone matching the search |
| Active (7d) | Last active within the past seven days |
| Inactive | Previously active, with last activity more than seven days ago |
| Pending | No activity or recorded invitation, including people awaiting their first onboarding cycle |
| Initiated | No activity, at least one invitation pending and no confirmed delivery |
| Invited | No activity and at least one confirmed delivery |
| Failed | No activity and all recorded invitation attempts failed |
| Walk-in | Contacted Jarvis without matching an enabled onboarding group |

**Last active** shows the timestamp stored in the database. Only a verified
incoming message updates its sender’s timestamp. Management sign-ins,
outgoing messages and messages from other group members leave it unchanged.
Older timestamps may still reflect a sign-in until the person sends another
message. Walk-in can overlap with an activity category. Each row shows the person's
name and last activity. Hover over a row or focus its message button to
onboard one person again. For a batch, select the people and choose
**Onboard again** in the floating action bar.

A verified first DM creates a Jarvis user. Automatic and repeat onboarding
use the winning cohort. Without a match, new users remain eligible for
later onboarding. Jarvis sends a direct welcome via
each configured account on a deployed platform where the recipient
has a verified identity. The connector finds the platform account without a
prior conversation, personal connection or Jarvis login. GS only provides
directory discovery and membership information. A queued request does not
confirm delivery.

## Cohorts

In **Overview → Cohorts**, add a cohort with **Default** for walk-ins.
Default replies to walk-ins when they send a new verified direct message.
Saving it sends nothing. For automatic LDAP onboarding, select a real
group such as Engineering. Only matching LDAP groups compete by priority.

Select at least one group. Search by name or ID, or enter an ID manually
before sync. Any selected group can match. The lowest priority number
wins. Equal priorities have no defined winner. Default is stored as null and grants no group membership.

If no cohort includes **Default**, you can customize the walk-in error message
under **Overview → Cohorts**. Jarvis replies on the same service when a
verified sender has no enrollment and matches no cohort. The placeholder shows the default reply from the backend’s
`DEFAULT_WALK_IN_ERROR` constant. Keep the placeholder and constant identical.
Clear the field and save to restore the default. A sender who receives the error
receives it on each new DM until a cohort matches. Adding Default hides
the setting. The next verified DM triggers the welcome.

Set the system prompt, **Onboarding Message** and suggested connections.
Messaging connectors show the cohort message followed by eligible skills
in priority order. Include any desired links in the message. Suggested
connections appear in the separate LibreChat greeting. Either the message
or the skills can stand alone. If both are empty, Jarvis skips the invitation.
Configure each group’s message under [Overview → Skills](resource-library.md#configure-a-skill).
New members are onboarded automatically. Defaults are copied once and
grant no permissions.

For **Onboard one user**, select a verified person and copy any cohort.
This works without membership in the selected groups.

Each normalized LDAP email has one enrollment per organization. MongoDB
stores the copied prompt, account verification and conversation binding.
The cohort ID is not retained on the user account.
Subsequent changes to the cohort leave the copied defaults,
message routing and history intact. The [resource library](resource-library.md)
checks current group access separately for each shared item request.
Every active onboarded account sees the same supported integrations.
Each person still authorizes their own data. The separate administrator
check uses the signed identity assertion.

## LDAP identity

GS trusts the email attribute on each returned group member. It trims
whitespace and casefolds addresses without a directory-wide lookup.
GS stores the normalized email
encrypted. The user key `ldap_uid(org, email)` is
`digest(org, "email", normalize_email(email))`. Group discovery uses organization and group ID. Cohorts are organization-scoped.

At sign-in and session refresh, Jarvis uses the authenticated OIDC user's
`email` and organization directly. No LDAP match, GS record, cohort or
email verification flag is required. Connectors must resolve each native
account unambiguously. Group authorization remains independent.
The onboarding worker uses organization and normalized email for enrollment,
invitations and delivery. It receives no OIDC configuration and never looks
up a user by issuer or subject. Require a unique Chat owner and preserve
the exact owner and native account bindings. Reject mismatches. Sign-in
and Jibre handle protocol-specific identity checks.

**Do not recycle addresses.** A different normalized email creates a new
identity. Reissuing an old address recreates the same user key and risks
exposing the previous user's data. Self-assigned addresses can also allow
impersonation. Restrict account creation and email changes at the directory,
sign-in provider and messaging services. Never silently reassign a binding.

## Discovery and activation

The onboarding Deployment runs `python -m jarvis onboarding`. GS publishes
all available LDAP group IDs and names to `discovered_groups` in MongoDB,
even with no cohorts. The API reads fresh entries for the organization
and returns `groups` suggestions with `id` and `name`. GS queries members
only for configured groups. A suggestion alone never triggers onboarding.

The **Verified user** picker excludes
already enrolled or expired users. If it is empty, check directory sync.
Use **Overview** for repeat onboarding.
During activation, Jibre creates a missing LibreChat account before issuing
a token. Jarvis checks the owner and configures the personal LiteLLM key
in that account. The user can sign in later. Revalidation checks
the account itself independently of any group. Inactive accounts lose
access and stale directory data expires after three polling intervals.

Grant both API and worker access to `people`, `discovered_groups`,
`enrollments`, `cohorts` and `onboarding` in Jarvis. The worker also needs
index creation and access to LibreChat users, conversations and messages.
Before upgrading, back up the databases and stop old workers. Store all monitored memberships in MongoDB before choosing a cohort,
including memberships beyond the first match. Reuse an existing welcome chat
only after verifying its owner and tenant. Historical chat content is retained.

The chart renders a nonsecret LibreChat ConfigMap named by `librechat.librechat.existingConfigYaml`. The `jarvis` Streamable HTTP MCP server uses the private backend Service origin plus `/api/mcp`. LibreChat supplies the service token from its environment and identifies the signed-in user via `X-Jarvis-User`. Preserve Authorization and the user header at the gateway, suppress request body and header logging and route the entire /api prefix to BE. Use `chatConfig` for additional LibreChat settings. Restart LibreChat after changing this mounted file or rotating its token. Allow the Jarvis origin through any MCP destination restrictions and provision the site CA in LibreChat. Keep scheduled chats opt-in and require explicit unattended authorization.

For optional personal mining on Slack and Mattermost, users follow the onboarding link to a signed-in Jarvis form to submit credentials. Never paste platform secrets into conversations or model prompts. Jarvis encrypts them in MongoDB. The MCP tools initiate setup and queue mining for the linked user. Group prompts, user mappings, account credentials, source scopes and checkpoints stay out of Helm values.

[Back to the deployment overview](../README.md#deployment)
