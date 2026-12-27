---
name: service-grants
description: Issue short-lived encrypted references for an authorized service configuration.
---

Use scripts/service.py in the same MongoDB transaction as the configuration read.
Only the BE configuration handler selects the organization, platform, configuration
and decrypted settings. A list of configuration revisions cannot grant access.
A pending Mattermost account can receive a grant for identity verification only.

Keep the ID bound to encrypted settings and the platform key. Return both Slack
references together. Reuse grants only when every reference has more than 45
seconds remaining within the 60-second lifetime. Otherwise seal the whole set
under the same IDs and expiry. Exclude uid and all secret values from responses.
Serialize renewal against edits even after TTL removal. Revoke the previous set
on configuration replacement, removal or key change. Leave established network
sessions to the connector host. A failed resolution requires fresh configuration.
