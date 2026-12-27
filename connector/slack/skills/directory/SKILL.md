---
name: directory
description: Match Slack members to Jarvis directory entries for one service configuration.
---

Use `scripts/run.py` (`Directory.resolve`) after authenticating the workspace and service user. Serialize refreshes per configuration. Reuse a snapshot for up to 60 seconds only while the instance, service user, revision and directory digest match. Force a refresh for a button click.

Read every workspace member page before publishing. Reject duplicate member IDs. Trim and casefold email, exclude inactive, invited, foreign, service and automated accounts, and exclude addresses claimed by multiple active members. Preserve the distinction between eligible human senders and matched Jarvis recipients. A walk-in can be eligible without a directory UID.

Publish only unique UID and member pairs at the current revision. Validate the returned configuration and both fresh grants against this session before replacing the cache. On a change or partial read, stop the pass. Do not reuse an expired snapshot or transfer a binding.
