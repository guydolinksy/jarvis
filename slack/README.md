# Slack direct messages

Use one Slack workspace per deployment. Start a new agent conversation by sending a top-level text DM to Jarvis. Reply in that Slack thread to continue it. Channel messages, file uploads, edits, bots and unlinked users are ignored. The connector follows its last completed response ID. Continuing the same branch from the web is outside this Slack workflow.

## Provisioning

1. Create an internal Slack app from [manifest.yaml](manifest.yaml). Install it in the approved workspace. Create an app-level token with `connections:write`. Keep native LibreChat Slack integration disabled for this app. Socket Mode uses outbound HTTPS and WSS, with no inbound port.
2. Enable [background Responses](https://www.librechat.ai/docs/features/background_responses) on LibreChat v0.8.9 with transaction-capable MongoDB, Remote Agents access and a named agent. Set `LIBRECHAT_URL` to the dedicated HTTPS origin without a path. Use a trusted certificate.
3. Mount a read-only Kubernetes Secret at `/run/secrets/slack` with files `bot_token` (xoxb), `app_token` (xapp), `encryption_key` (a stable Fernet key, 32 random bytes encoded as URL-safe base64) and `bindings.json`. Protect Secret storage with encryption at rest and restricted access. Never commit credentials.
4. Independently verify each Slack workspace and member ID against the approved LibreChat account. Issue that user's own Agent API key with access to the selected agent. The key determines the actual execution identity. The principal is an administrator-supplied immutable account ID for routing isolation. Never accept a mapping from a DM. Use an array like this in `bindings.json` with real values supplied only in the Secret.

```json
[{"team":"T_WORKSPACE","user":"U_MEMBER","principal":"ACCOUNT_ID","agent":"agent_ID","api_key":"USER_AGENT_API_KEY"}]
```

Build the image with this directory as context. Run one replica with Recreate strategy and a persistent writable /data volume for UID and GID 10001. Allow outbound access to Slack API and Socket Mode hosts, LibreChat and DNS. Restart after token changes. Bindings are reread for each event and worker step. To revoke immediately, revoke the user's Agent API key and remove their binding. Drain pending jobs before rotating the encryption key or changing execution credentials.

## Delivery and recovery

SQLite stores encrypted pending DM payloads, hashed thread scopes, response IDs and event IDs. Completed payloads are cleared, event deduplication lasts 30 days and conversation heads persist. Secure the volume and its backups. A single worker schedules one step per eligible thread in arrival order within each thread. Requests reuse the Slack event ID scoped to the workspace on retries. Review prompts direct users to LibreChat. Failed turns leave the last successful parent unchanged.

A crash after Slack accepts a reply but before SQLite commits can duplicate that reply. Persistent Slack delivery errors block that thread until corrected. A lost database loses thread history. Do not reuse a volume with another workspace. The worker logs error categories only. No installation or pilot verification has been performed.
