---
name: mattermost-access
description: Verify an administrator's service identity or provision a personal sync token.
---

Use scripts/accounts.py for explicit verification or creation. Verify the site
and require a live account with a valid native ID and username. Configuration
edits defer verification to the next real connector operation.

For personal access use only the selected approved site. Accept a login only
for the owner's verified email and an active human account. Require the token
response to match that account. Attempt logout even if issuance fails.
Revoke only the stored personal token for a continuous binding. Record uncertain
revocation without logging credentials or repeating a write.
