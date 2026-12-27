---
name: jabber-replies
description: Consume configuration-bound direct replies, private deliveries and verification claims.
---

# Relay private answers

[Workflow implementation](scripts/run.py)

Run one `replies` loop per active session. Back off failed claims and refresh on revision conflict. Dispatch verification claims without sending. For direct turns require the original allowed sender, private channel and thread. For private results resolve the exact verified recipient and honor any channel pin. Recheck live settings before delivery.

Submit one plain stanza of at most 4000 characters. Wait up to five seconds for its correlated receipt. Report definitive missing destinations separately from uncertainty. A consumed claim cannot be replayed even when sending, confirmation or result reporting fails. Continue to the next claim.
