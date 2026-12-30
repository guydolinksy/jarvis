---
name: personal
description: Verify freshness and send an explicit message as the authorized Slack member or Jarvis bot.
---

Use `scripts/run.py` through the private listener only for an explicit send authorized by BE. The host supplies the exact personal grant or service session. Verify the selected workspace, sender type, member and active unshared destination. Require personal channel access or the service's known group or allowed DM peer. Keep other delivery workflows separate.

Reject overlapping sends to the same workspace and channel. Immediately before posting, read all retained roots and their threads, then recheck the channel head. Compare exact Slack timestamps with the offset-aware cutoff regardless of author or page order. A newer message means stale. Missing coverage, rate limits, malformed timestamps or incomplete pagination prevent sending.

Submit escaped plain text once. Require a matching channel, sender and timestamp for success. Treat ambiguous writes and receipts as uncertain. Never retry or switch senders.
