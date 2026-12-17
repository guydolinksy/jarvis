# Mattermost direct-message connector

Run one worker per bot with Recreate updates and persistent, private storage at
/data writable by UID/GID 10001. The Docker build context is mattermost/.
Python 3.13 standard library only. No listening ports. Allow DNS and outbound
HTTPS to Mattermost and LibreChat. Use trusted certificates and synchronized clocks.

Set MATTERMOST_URL and LIBRECHAT_URL to HTTPS site roots without API suffixes.
Inject MATTERMOST_BOT_TOKEN and MATTERMOST_LINKS_JSON from Kubernetes Secrets.
The latter has this shape (replace placeholders before deployment).

    {"<26-character Mattermost user ID>":{"agent_id":"<agent ID>","api_key":"<personal Agent API key>"}}

An administrator must verify both accounts and the approved agent before
adding each binding. Never use a shared key or accept a binding from chat.
Remove the binding and restart the worker to revoke access. Revoke the upstream
key separately. Key rotation or agent changes start fresh routing state and
leave previous jobs inactive. Finish outstanding turns before rotating.

The bot needs permission to open direct channels with linked users, read their
posts and threads, and reply. On startup the worker opens those DMs and starts
at first registration time, skipping earlier history. It polls every five seconds
plus processing time. Send text as a top-level DM to start a conversation.
Reply in that thread to continue. Group channels, attachments and edit events
are outside scope. Only linked DMs are read. Text is fetched at submission time.

Enable LibreChat [background Responses](https://www.librechat.ai/docs/features/background_responses)
with transaction-capable MongoDB and remote agent permissions. Confirm the
selected release supports submission, polling and previous_response_id before
enabling. Use connector-only conversations. Web edits are not synchronized.

SQLite holds routing identifiers and job progress, without message bodies or
raw keys. Protect the volume. Failed HTTP calls retry and can block that thread
until configuration or access is restored. Check status codes in worker output.
Submission retries use a stable idempotency key. Reply retries look for bot-owned
post markers, so deleted or inaccessible markers can cause duplicate delivery.
No automatic approval of tool actions. Pending reviews require LibreChat access.
