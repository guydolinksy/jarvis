---
name: teams-inbound
description: Admit verified Teams messages in native order and checkpoint each receipt.
---

Run `receive` in `scripts/inbound.py` at the account's configured interval.
When replies are also due, run the bounded reply batch first. Clear
departed group rosters and apply configured opt-in IDs only on group discovery.
Start at the latest of account start, channel start and saved cursor. Ignore
service echoes, unsupported content and messages outside the authorized roster.

Recheck the sender and roster before forwarding. Use the published directory
for group senders and live email proof for DMs. BE checks GS and determines
enrollment and recipients. A sender need not already have an agent.

Only an accepted DM may trigger the supplied walk-in error. Recheck that same
peer and DM under the send lock. Attempt once before checkpointing. Advance by
compare-and-set only on accepted or duplicate receipts. A duplicate after a
lost cursor update cannot trigger another error reply.
