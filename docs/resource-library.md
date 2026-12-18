# Resource library

An administrator publishes a skill, agent or prompt template in Jarvis and selects the OIDC groups that can see it. A user can preview a shared item and pull it into their own Jarvis account. Each copy contains the name, description, type and text at the time of the first pull. Pulling it again returns the existing copy. This action does not install software, activate tools or create a running LibreChat agent.

## Who can see an item?

The catalog checks the signed-in user’s current groups at the issuer’s UserInfo endpoint. UserInfo must use the same literal top-level membership key as the ID token (`OIDC_GROUPS_CLAIM`, default `groups`). The returned subject must match the Jarvis session. An enabled item appears if at least one of its audience IDs exactly matches a current group ID. Use the IDs returned in the provider’s `groups` claim. Display names or SCIM IDs work only if they are the same values.

Jarvis repeats this lookup when opening or pulling an item, even if the user already saw it in the list. For example, if a user leaves the only matching group after opening a preview, the next pull is denied. Anyone who already pulled a copy keeps it. Editing, disabling or deleting the original leaves independent copies unchanged.

The provider must return current group information. A provider that serves a login-time snapshot cannot reflect removals immediately. Verify this behavior when selecting an identity provider. A missing or malformed claim, mismatched subject or unreachable provider blocks catalog access. A valid empty group list grants access to no items. Neither administrator status nor an onboarding preset grants ordinary catalog access.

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

Admin publications use `kind` (`skill`, `agent` or `prompt_template`), `name`, `description`, `body`, `groups` and `enabled`. The audience belongs to the publication. Jarvis does not save a membership list for the user, record which group authorized a pull or subscribe copies to later updates.

## Deployment

Allow the API to reach the configured issuer’s discovery and UserInfo endpoints. Configure the provider to return current group membership in UserInfo for the Jarvis client. Include both destinations in restricted `network.httpsTo.be` rules or the full egress override. Grant the API read, write and index creation permissions on `resource_catalog` and `resource_copies` in Jarvis MongoDB. Keep per-user group information out of Helm values and Compose. See [Docker Desktop configuration](../local/README.md#resource-library) for local setup.
