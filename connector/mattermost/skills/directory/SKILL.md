---
name: directory
description: Verify service accounts, resolve directory bindings and establish DM recipients.
---

# Mattermost directory

Before polling or validating a callback, run `configuration` in
[scripts/directory.py](scripts/directory.py) under the account lock. Match
the configured instance and native account. Confirm a pending edit with a
pinned account read and its original revision. Reload the configuration and
recheck the token, site and account before publishing identities.

Accept only unique normalized email and native ID pairs that agree in both
directions. Exclude bots, remote, deleted and service accounts. Reject a
binding transfer or a partial scan. Cache verified mappings for at most
60 seconds per revision, site, account and directory. A walk-in may have no
directory row, but an ambiguous directory match is ineligible.

For an onboarding or unpinned private target, force one synchronous refresh
on a missing mapping and recheck the credentials, identity and recipient.
Open a DM only for a verified target. Require exactly the two expected
participants and recheck the recipient after opening it.
