# Resource library

Administrators choose which groups can see each skill, agent or prompt template. A user can preview a shared item and pull it into their own Jarvis account. Each copy contains the name, description, type and text at the time of the first pull. Pulling it again returns the existing copy. This action does not install software, activate tools or create a running LibreChat agent.

## Configure a skill

In **Overview → Skills**, select one or more allowed LDAP groups from the dropdown. Any LDAP group can grant access, even if it belongs to no cohort. Saving makes the skill available to those groups immediately. To remove access for one group, remove its row and save. Delete the skill to remove it from the catalog for everyone.

Turn on **Show in onboarding** for a group and enter its message. You can save both settings before adding the group to a cohort. A warning icon beside the group explains that its message takes effect only when you explicitly add the group under **Overview → Cohorts**. Removing a group from its last cohort pauses its message and keeps the saved settings and skill access intact.

For automatic onboarding, the matching cohort with the lowest priority number supplies the invitation prefix. Jarvis checks current synced directory membership and skips groups without a cohort priority. **Default** grants no membership.

For each skill, Jarvis chooses one enabled message from the eligible group with the lowest priority number. A group in several cohorts uses its lowest number. The invitation lists messages in ascending priority order. Equal priorities have no guaranteed winner or order.

## Who can see an item?

The catalog checks the signed-in user’s current groups at the issuer’s UserInfo endpoint. UserInfo and the signed ID token must both use the top-level `groups` array. The returned subject must match the Jarvis session. An enabled item appears if at least one of its audience IDs exactly matches a current group ID. Use the IDs returned in the provider’s `groups` claim. Display names work only if they are the same values.

Jarvis repeats this lookup when opening or pulling an item, even if the user already saw it in the list. For example, if a user leaves the only matching group after opening a preview, the next pull is denied. Anyone who already pulled a copy keeps it. Editing, disabling or deleting the original leaves independent copies unchanged.

The provider must return current group information. A provider that serves a login-time snapshot cannot reflect removals immediately. Verify this behavior when selecting an identity provider. A missing or malformed claim, mismatched subject or unreachable provider blocks catalog access. A valid empty group list grants access to no items. Neither administrator status nor a cohort grants ordinary catalog access.

## API boundaries

All paths below are relative to `/api/v1`. Use the authenticated Jarvis session. The browser sends an encrypted, path-scoped HttpOnly session cookie for catalog requests. The API uses it to contact UserInfo. Never include bearer tokens or membership claims in request bodies, URLs or logs. Sign in again if the credential expires.

| Request | Authorization and result |
| --- | --- |
| `GET /resources` | Resolve current groups and list eligible items with their copy status. |
| `GET /resources/{id}` | Resolve groups again before returning the shared text. Hidden and unknown IDs return 404. |
| `POST /resources/{id}/pull` | Send an empty body. Recheck eligibility and return the caller’s independent copy. |
| `GET /copies`, `GET /copies/{id}` | Return only the caller’s own saved copies. These are independent of the shared catalog. |
| `GET /admin/resources`, `POST /admin/resources` | Administrators list or publish shared resources. |
| `PUT /admin/resources/{id}`, `DELETE /admin/resources/{id}` | Administrators replace or remove a publication. |

Admin resources use `kind`, `name`, `description`, `body` and `groups`. For skills, each group entry contains `group_id`, `show_in_onboarding` and `onboarding_message`. Agents and prompt templates use an array of group IDs and a separate `enabled` flag. The audience belongs to the publication. Jarvis does not save a membership list for the user, record which group authorized a pull or subscribe copies to later updates.

## Deployment

Allow the API to reach the configured issuer’s discovery and UserInfo endpoints. Configure the provider to return current group membership in UserInfo for the Jarvis client. Include both destinations in restricted `network.httpsTo.be` rules or the full egress override. Grant the API read, write and index creation permissions on `resource_catalog` and `resource_copies` in Jarvis MongoDB. Keep per-user group information out of Helm values and Compose. See [Docker Desktop configuration](../local/README.md#resource-library) for local setup.
