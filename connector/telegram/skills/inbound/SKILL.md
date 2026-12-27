---
name: inbound
description: Accept private Telegram text and account-link commands from the bot's ordered update stream.
---

Use `scripts/workflow.py` for message updates only. Require a real private sender whose numeric ID matches the chat. Exclude bot echoes and messages older than the configuration's persisted start time at Telegram second precision. Ignore edited posts, group traffic and ambiguous topics.

Accept a plain /start for enrollment. Accept a link nonce only in a complete, unforwarded start command for this bot. Discard pasted links and malformed commands. Preserve other typed text, the original topic, timestamp and message ID.

Submit the scoped receipt to Jarvis. Leave account binding, enrollment and conversation creation to the backend. Treat rejection and duplicates as handled without sending a notice. Only an accepted receipt can authorize a private notice. Protect link codes against forwarding and never repeat an uncertain send.

Return control to the single poller for cursor persistence. On a revision conflict reload the saved position. Keep transient receipt failures recoverable with the same message ID.
