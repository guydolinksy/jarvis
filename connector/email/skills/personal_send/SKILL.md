---
name: email-personal-send
description: Submit one plain-text message from an authorized owner's mailbox.
---

Invoke `scripts/submit.py` only through the private listener after it verifies the owner, configuration, recipient, grant expiry and send permission. Reject a disabled grant or unexpected credential or configuration fields before connecting. Accept one real ASCII address per envelope field. Use only the authorized SMTP password and bind From to the login mailbox.

Connect once, authenticate once and require acceptance of the exact recipient. Return the generated Message-ID only after DATA receives 250. Distinguish explicit rejection from unavailable transport. Treat a lost DATA response or unexpected final reply as uncertain. Do not retry or switch identities.
