# Resource library

Open **Resources** to compare the skills available to you with those in your LibreChat account. Jarvis checks the native skill name and compares content checksums. For example, **Calendar** declares `native_name: "jarvis-calendar"` in its JSON file. The display title can change independently of that identifier. A skill without an explicit identifier derives its native name from its title.

- **Missing** — Add the skill to LibreChat.
- **Current** — The contents match. No pull is needed.
- **Different** — Review your personal version before pulling the catalog version. Pulling replaces the matching skill’s instructions.
- **Conflict or unavailable** — Resolve ambiguous names or restore account access before changing anything.

Jarvis installs missing personal copies during onboarding for all modes except **Available in UI**. It leaves personal edits intact. You can also see personal skills created in LibreChat that have no matching catalog entry. Agents and prompt templates keep their independent Jarvis copies.

## When a skill runs

Import [Assistant overview](../skills/jarvis.json) and [Conversations](../skills/jarvis-conversations.json) together. The first supplies a one-paragraph overview on every eligible turn and directs the model to the second for conversation search. Edit the published instructions in **Overview → Skills**. Existing personal copies receive content changes when their owners pull updates in **Resources**.

In LibreChat, check **Available to agent** and the agent’s Skills settings. The model can choose from the eligible names and descriptions, or you can select a skill with `$`. An eligible skill with `always-apply: true` in its native `SKILL.md` loads its instructions on every turn within LibreChat’s limits. **Auto install** controls installation only. **Auto use** also sets the native flag. Loading instructions leaves tool selection to the model. Code execution requires separate runtime support. See [LibreChat Skills](https://www.librechat.ai/docs/features/skills).

## Import skills

In **Overview → Skills**, select one or more JSON files in the import picker. Each file contains one skill. A single file opens in the editor. For multiple files, review the selection and any file errors before confirming. A successful import creates a new skill and leaves existing publications unchanged.

Import keeps an explicit **Default** row. If a file has no Default row and includes **Auto install**, **Highlight in onboarding** or **Auto use**, review the new Default row before saving. It extends that action to everyone at onboarding. When settings differ, choose the intended Default action. Pull-only files retain their original audience.

Import [Intent Classification](../skills/jarvis-intent-classification.json), [Sending Messages](../skills/jarvis-sending-messages.json) and [Approval Replies](../skills/jarvis-approval-replies.json) together. All three use Auto install. Owners can pull updated skills from Resources. Keep personal edits until the owner explicitly replaces them.

Import [Agents](../skills/jarvis-agents.json), [Scheduled Tasks](../skills/jarvis-scheduled-tasks.json), [Localize](../skills/jarvis-localize.json), [Storage](../skills/jarvis-storage.json) and [Task Management](../skills/task-management.json) together. All five install for Default. The welcome highlights Task Management so the owner can start Morning Brief setup. Assign the same audience to all five when adding groups. Import alone creates no schedules. A native scheduled chat needs a saved agent, a timezone and a prompt. During setup, reuse an appropriate saved agent or create one through Jarvis MCP. For Morning Brief, identify the owner’s workdays and holiday rules. A scheduled conversation can run even while Alfred is offline. The scheduled prompt calls [contact_user](channel-routing.md#private-contact-from-jarvis-mcp) once per message. Leave routing blank to use the current primary. A saved prompt is a copy. Updating an existing skill alone does not change an existing schedule. Repeat setup with the same schedule name to update its prompt.

For example, select [Calendar](../skills/jarvis-calendar.json) and [Meeting Coordination](../skills/meeting-coordination.json) together. The first file sets **Auto install** for Default and the second sets **Highlight in onboarding**. Each file supplies its own mode. The name prefix has no effect on access or onboarding.

### Updating an existing Morning Brief

Review and update [Conversations](../skills/jarvis-conversations.json), [Storage](../skills/jarvis-storage.json) and [Task Management](../skills/task-management.json) together. Refresh the saved prompt by repeating setup for the existing Morning Brief. The scheduled chat uses `search_conversations` without a keyword and pages through the retained interval. Personal task state stays at `morning-brief/state.json`. Keep the last successful checkpoint if a page or original is unavailable. The deployment does not import legacy records into the new index.

## Configure a skill

In **Overview → Skills**, select one or more groups from the dropdown. Any LDAP group can grant access, even if it belongs to no cohort. Saving makes the skill available to those groups immediately. To remove access for one group, remove its row and save. Delete the skill to remove it from the catalog for everyone.

Choose one mode for each group.

| Mode | What the user sees |
| --- | --- |
| **Available in UI** | The skill appears in the library. The user can save a copy at any time. |
| **Auto install** | Jarvis silently adds a missing personal copy to LibreChat. |
| **Highlight in onboarding** | Jarvis installs the skill before sending the welcome, then includes its name and message. Selecting it starts a private chat turn. |
| **Auto use** | Install the skill and load its instructions on each eligible turn. If a personal copy exists, keep its content and enable the native setting. |

A button, confirmed link or typed reply never installs a skill. Only **Highlight in onboarding** enables the message editor and requires a message. Changing modes keeps the saved text. You can configure a group before adding it to a cohort. A warning marks groups whose onboarding actions are inactive.

In **Allowed groups**, choose **Auto install**, **Highlight in onboarding** or **Auto use** on **Default** to reach everyone at onboarding, including directory users. This does not enroll anyone. **Available in UI** on Default alone remains limited to eligible Default walk-ins. Remove the row to withdraw access. A real LDAP group named Default stays separate. In a private Telegram chat, use `/skills` to list Default skills and `/skill <name or ID>` to read one. Keep private instructions and secrets out of these skills.

If several groups match, Jarvis takes one onboarding action per skill. The lowest numeric cohort priority wins. For example, **Available in UI** at priority 1 suppresses a Default push at priority 10. Without a Default cohort, the Default action comes last. Welcome messages appear in ascending priority order. Equal priorities have no guaranteed winner or order.

Repeat onboarding restores missing copies for all three installation modes. Only **Auto use** enables always-apply on an existing copy. Saving a skill does not run it or install software.

To offer Alfred at onboarding, choose **Import skill** and select [alfred.json](../skills/alfred.json). Review the audience, add any intended directory groups and [publish the installers](onboarding.md#publish-alfred-installers) before offering downloads. Save the draft to publish it.

## Who can see an item?

The catalog checks the signed-in user’s current groups at the issuer’s UserInfo endpoint. UserInfo and the signed ID token must both use the top-level `groups` array. The returned subject must match the Jarvis session. An enabled item appears if at least one of its audience IDs exactly matches a current group ID. Use the IDs returned in the provider’s `groups` claim. Display names work only if they are the same values.

Jarvis repeats this lookup when opening or pulling an item, even if the user already saw it in the list. For example, if a user leaves the only matching group after opening a preview, the next pull is denied. Anyone who already pulled a copy keeps it. Editing, disabling or deleting the original leaves independent copies unchanged.

The provider must return current group information. A provider that serves a login-time snapshot cannot reflect removals immediately. Verify this behavior when selecting an identity provider. A missing or malformed claim, mismatched subject or unreachable provider blocks catalog access. An empty group list grants no directory access. Skills explicitly shared through Default follow the rules above. Neither administrator status nor a cohort grants ordinary catalog access.

## API boundaries

All paths below are relative to `/api/v1`. Use the authenticated Jarvis session. The browser sends an encrypted, path-scoped HttpOnly session cookie for catalog requests. The API uses it to contact UserInfo. Never include bearer tokens or membership claims in request bodies, URLs or logs. Sign in again if the credential expires.

| Request | Authorization and result |
| --- | --- |
| `GET /resources` | Resolve current groups and list eligible items with their copy status. |
| `GET /resources/{id}` | Resolve groups again before returning the shared text. Hidden and unknown IDs return 404. |
| `POST /resources/{id}/pull` | For skills, send the displayed `checksum` and `local_checksum` (null when missing). Refresh on conflict. For other resources, send an empty body. |
| `GET /copies`, `GET /copies/{id}` | Return the caller’s native LibreChat skills and Jarvis copies of agents and templates. |
| `GET /admin/resources`, `POST /admin/resources` | Administrators list or publish shared resources. |
| `PUT /admin/resources/{id}`, `DELETE /admin/resources/{id}` | Administrators replace or remove a publication. |

Admin resources use `kind`, `name`, `description`, `body` and `groups`. For skills, each group entry contains `group_id` (null for Default), `mode` (`pull`, `option`, `push` or `always`) and `onboarding_message`. Agents and prompt templates use an array of group IDs and a separate `enabled` flag. The audience belongs to the publication. Jarvis does not save a membership list for the user, record which group authorized a pull or subscribe copies to later updates.

## Deployment

Allow the API to reach Jibre, LibreChat’s internal skills API and the configured issuer’s discovery and UserInfo endpoints. Configure the provider to return current group membership in UserInfo for the Jarvis client. Include both destinations in restricted `network.httpsTo.be` rules or the full egress override. Grant the API read, write and index creation permissions on `resource_catalog` and `resource_copies` in Jarvis MongoDB. Keep per-user group information out of Helm values and Compose. See [Docker Desktop configuration](../local/README.md#resource-library) for local setup.
