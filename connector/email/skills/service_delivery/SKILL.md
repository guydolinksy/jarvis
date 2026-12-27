---
name: email-service-delivery
description: Send one leased welcome from its configured service mailbox.
---

Use `scripts/deliver.py` only for an outbound claim with its own job-bound SMTP password. Use the login mailbox as sender and exactly the claimed recipient. Reject reserved Telegram addresses.

Render the welcome first, followed by skills in supplied order. Pair confirmation links by position only when both lists align. Escape HTML and omit invalid generated links. Preserve authored links. Keep generated destinations out of plain text.

Submit once. The host reports success only on SMTP acceptance. A failed result post or uncertain delivery cannot authorize another submission. Do not infer failure from a missing report.
