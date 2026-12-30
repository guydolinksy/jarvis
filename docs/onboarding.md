# Cohorts and personal mining

## Initialize personal restrictions

[Onboarding](../skills/jarvis-onboarding.json) supplies the ordered rules to the generic `restrictions_initialize` tool on the owner's first verified private onboarding reply or selection. The initial **clear intent** category applies only to trusted private chats. The owner can edit or remove it. A saved list, including an empty one, prevents reinitialization. Opening Restrictions or receiving a welcome alone creates nothing. The tool saves settings only. Jarvis checks the current rules at send_message time.

## Offer a personal connection

Import a file from [skills](../skills/) in **Overview → Skills**. Choose the audience and **Highlight in onboarding**. Configure a cohort for each group that should receive the message. Use the Jarvis public address that recipients can reach from their devices. A localhost address works only on the host running Jarvis.

| Skill | What the user authorizes |
| --- | --- |
| [Mattermost](../skills/mattermost.json) | Choose a site and channel IDs, then authorize token creation and recurring sync. [Mattermost permissions](https://docs.mattermost.com/developers/integrate/reference/personal-access-token) apply. |
| [Outlook](../skills/outlook.json) | Generate a dedicated upload token and start the [local collector](../alfred/README.md#outlook-inbox) with classic Outlook open. |
| [Email](../skills/email.json) | Choose Microsoft Graph sign-in or an IMAP app password for each mailbox. Allow send is off by default. IMAP connections can reuse the password for SMTP or use a separate one. |
| [Alfred](../skills/alfred.json) | Choose a Windows, macOS or Linux installer. Register the computer in My Connections after checking the account and device name. |

The signed-in owner can revoke a personal connection in **My Connections**. Revocation blocks reads through that connection immediately. Jarvis reconciles the associated search entries and private originals against remaining grants. Shared content stays available to other authorized owners. Keep credentials out of skill JSON and messages.

## Pair Alfred

Start in Alfred with your site address and device name. Confirm the device in a signed-in browser, or generate a manual pairing code in **My Connections → Alfred devices** and enter it in Alfred. Use only a site address you trust. Anyone who redeems a code can pair a device with your account. Keep it out of chat and support tickets.

Each code is valid for ten minutes and one use. Generate a replacement to invalidate the previous code, or cancel the pending code. To disconnect an already paired device, revoke it separately. If pairing was interrupted, check the device list and Alfred’s status before trying again.

Keep Alfred running periodically with its OS vault unlocked. Alfred rotates the device credential after 60 days. If the computer stays offline beyond the 90-day credential lifetime, pair again. Renewal preserves the device ID and existing tool routes. Collector upload tokens and local MCP bearer tokens have their own lifecycle.

## Publish Alfred installers

[CI Publish](../ci/README.md) calls the [Alfred release script](../alfred/build-release.sh) and places versioned packages and stable relative links under `dist/alfred/`. Compose mounts the repository's `dist/` read-only at the frontend’s `/static/` URL. No installers ship in the frontend image.

For Helm, copy the contents of `dist/` to the root of the persistent volume selected by `workloads.fe.staticExistingClaim`. Preserve the `alfred/` directory and relative links. FE mounts that volume read-only at `/srv/jarvis/static`. A Mac release without `ALFRED_WINDOWS_BUILDER` skips Windows. Keep any previous Windows package and link in place.

| System | Public path |
| --- | --- |
| Windows | `/static/alfred/Alfred-Setup.exe` |
| macOS | `/static/alfred/Alfred.dmg` |
| Linux | `/static/alfred/alfred-linux` |

Before making the skill available, provide the packages for the deployment. The skill links resolve against the public Jarvis origin. Updating the JSON file in source control does not update an existing skill in the catalog.

## Delete a user

In **Overview**, select the delete action on a user’s row. Review their name
and ID, type `DELETE` and confirm. Only administrators can do this. They cannot
delete themselves. Jarvis reports success once it has removed the user’s
Jarvis settings, private workspace, import access, search data and stored LibreChat mappings. LibreChat accounts,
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
has a verified identity. On platforms with directory lookup, the connector can find the account before first contact. A Telegram bot can respond only after private contact. GS only provides
directory discovery and membership information. A queued request does not
confirm delivery.

## Choose a skill from a welcome

Jarvis installs skills marked **Highlight in onboarding** before sending the welcome. Only these skills appear in the welcome. Each action belongs to its intended recipient and lasts 24 hours.

| Where you receive the welcome | How to choose a skill |
| --- | --- |
| Slack and Telegram | Press a skill button to start a private LibreChat turn. That button disappears and the others stay in order. |
| Mattermost | Press a native skill button in the direct message. |
| Teams, Jabber and HTML email | Open the linked skill name, sign in to Jarvis if prompted and confirm the selection. Opening or previewing the link alone does nothing. |
| Plain-text clients | Read the skill name and description. No generated action URL appears. |

For example, choosing **Email** submits `Onboard skill Email` as your visible user message. Confirming a link from an email invitation starts the turn in your private **Getting started** conversation in LibreChat. The answer returns to the invitation email thread. Verified direct mail to the service mailbox also starts a turn. Jarvis preserves the user’s typed request and replies privately on that email thread. None of these actions installs a skill.

For Slack, follow the [app setup guide](../connector/slack/README.md) to enable interactivity and Socket Mode. Every Slack configuration requires a bot token (`xoxb-`) and an app-level token (`xapp-`) with `connections:write` from the same app. Leave a saved token blank when editing to keep it.

## Telegram without a domain account

Set up a Telegram bot and a **Default** cohort to let people onboard with a private text message or **Start**. Anyone who can reach the bot can use this path. Review the Default prompt and [skills](resource-library.md#configure-a-skill) before enabling it. Keep internal material restricted to the appropriate groups.

Each skill in a Telegram welcome has a button with its name. Tap a button to submit `Onboard skill <name>` as your next reply. Only that button disappears. The rest stay in order and can each be used once within 24 hours of the welcome. After the last click the message remains without buttons. If the buttons expire, type the skill name in the chat.

Jarvis identifies a standalone user by organization and numeric Telegram ID. The user can later choose **My Connections → Link Accounts** from a signed-in domain account. Confirm the Telegram ID only if it is your own. Earlier conversations and credentials remain separate.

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
For email identities the onboarding worker uses organization and normalized email for enrollment,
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

The chart renders a nonsecret LibreChat ConfigMap named by `librechat.librechat.existingConfigYaml`. LibreChat sends the owner's personal credential to the dedicated `jarvis` MCP service at `/api/mcp`. Onboarding installs it through Jibre and LibreChat’s native user plugins API, independently of LiteLLM keys. Only the MCP service should reach BE port 8002. Never put this credential in skill text, agent prompts or chat messages. Send public API traffic to port 8001. Suppress request body and header logging. Use `chatConfig` for additional LibreChat settings. Restart LibreChat after changing this mounted file. Allow the Jarvis origin through any MCP destination restrictions and provision the site CA in LibreChat. Keep scheduled chats opt-in and require explicit unattended authorization.

For optional personal mining on Slack and Mattermost, users follow the onboarding link to a signed-in Jarvis form to submit credentials. Never paste platform secrets into conversations or model prompts. Jarvis encrypts them in MongoDB. The MCP tools initiate setup and queue mining for the linked user. Group prompts, user mappings, account credentials, source scopes and checkpoints stay out of Helm values.

[Back to the deployment overview](../README.md#deployment)
