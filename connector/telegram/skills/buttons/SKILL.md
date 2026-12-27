---
name: buttons
description: Bind a welcome to its private post, submit single-use clicks and reconcile remaining buttons.
---

Run `scripts/workflow.py` under the bot's send lock for binding and click processing. Bind only the confirmed message ID and batch capability. Retry the identical backend binding once on transport or server failure. Never resend the post.

Acknowledge a well-formed callback ID independently of acceptance. Require a private message authored by this bot, a matching human peer and a valid opaque action. Reject forwarded or inaccessible posts. Submit the sender, chat, post, bot, callback and configuration revision to Jarvis. Only Jarvis can verify current ownership and 24-hour expiry, consume one action and submit the stored skill name.

For accepted or duplicate clicks, render only the backend's remaining ordered buttons. Reject state containing the clicked token or a regressing version. Clear the keyboard when empty. After an edit, fetch current state and converge on newer, smaller sets. Allow one transient correction from fresh state respecting cooldowns up to five seconds. Leave a failed projection for a future click. Never resubmit a turn to repair a keyboard.
