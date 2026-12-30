---
name: send-message
description: Apply owner restrictions and grant one freshness-checked submission.
---

Use scripts/send.py with the verified gateway principal. A private origin is
independent of model context. Prefer channel over connection over category.
Classify applicable categories with the owner's key and reject uncertain
results. Drop outranks Ask and Ask outranks Allow. Ask leaves the message unsent.
Recheck authorization and settings before submission. Require the destination
read on the sending session. Never retry an uncertain submission.

For Ask use scripts/ask.py with the verified current turn. Keep a primary-DM
request in that DM. Otherwise require a known origin and exactly one proven
primary DM. Queue a single untrusted quotation with the original proposed
sender, configuration, destination, text, timestamp and native turn IDs.
Exclude caller context. Pin the primary version, account, chat and rule
snapshot. Drop on missing or changed evidence. Do not fan out or reroute.
Keep only a deduplication receipt after delivery or failure. A queued request
is unconfirmed and a delivered request grants no authority. Do not interpret
approval replies or submit the proposed message.
