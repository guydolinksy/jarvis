---
name: delivery
description: Deliver private bot messages, notices and claimed replies with one ordered writer per configuration.
---

Use `scripts/workflow.py` for private service submissions and one backend reply claim at a time. Require the active worker, exact bot and configuration, Telegram instance and numeric private peer. A personal send has no authorized Telegram implementation. Never substitute the bot.

For MCP `send_message` through private `POST /send`, use `assistant_send` only for the assistant. BE authorizes the destination. Read the exact private peer with `getChat` under the selected worker's lock and recheck the session and revision. A pinned message from this chat dated strictly after `at` proves staleness. Otherwise report freshness unavailable, including on errors or ambiguous timestamps. The Bot API cannot establish complete two-way history across topics. Leave the long poll and cursor alone. Do not post or fall back to ordinary delivery.

Keep sender replies in the original private chat and topic. Reject conflicting fields on a private route. Return unknown for continuity verification because another bot cannot prove ownership of an earlier DM from a peer ID alone.

Serialize claims, notices, welcomes and service messages with keyboard changes. Recheck the scoped revision and session before each chunk. Send in order with the keyboard only on the last chunk of its batch. Bind that post before releasing the lock.

Report a definitive unreachable recipient only before any successful part. Stop on partial or uncertain writes and report unknown for a claim or unconfirmed for a service submission. Return the claim result under its original ID and revision. Never retry an uncertain message.
