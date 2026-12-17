# Jabber connector

Run one jarvis-jabber pod with Recreate updates. Build from this directory.
It accepts direct XMPP chat text from explicitly linked bare JIDs. A distinct
XMPP thread starts a distinct conversation. Clients that omit the thread share
one default conversation per linked user and agent. No group or file handling.

## Pilot prerequisites

1. Use a dedicated single-tenant LibreChat v0.8.9 instance. Apply
   `git apply /path/to/jabber/librechat.patch` at its source root before
   building the LibreChat image. Use that image on all relevant replicas.
   Enable endpoints.agents.remoteApi.background.enabled, durable queue workers,
   transaction-capable MongoDB, shared secrets and the public HTTPS DOMAIN_CLIENT.
   The public [Responses API](https://www.librechat.ai/docs/features/background_responses)
   handles execution. The pilot also depends on the pinned internal message schema.
2. Have the database administrator apply index.js with mongosh in that
   LibreChat database before enabling the connector. Reserve the UUID prefix
   4a414242-4552- for Jarvis. Check for existing collisions before roll-out.
   Give history_uri only find and listIndexes on messages. This is privileged
   access to chat history. The adapter requests only graph metadata. Use a
   separate empty database for state_uri with read/write and createIndex.
3. Provision a dedicated XMPP account with mandatory STARTTLS, trusted server
   certificate and direct messages. Restrict network access to the XMPP server,
   MongoDB and LibreChat. Provide a Secret mounted read-only as
   /etc/jabber/config.json. Example placeholders follow.

```json
{
  "jid": "jarvis@example.org",
  "password": "<bot password>",
  "host": "xmpp.example.org",
  "port": 5222,
  "librechat": "https://chat.example.org",
  "state_uri": "mongodb://<credentials>@mongo/jabber?tls=true",
  "history_uri": "mongodb://<credentials>@mongo/librechat?tls=true",
  "encryption_key": "<Fernet key, 32 random bytes encoded as URL-safe base64>",
  "links": {
    "person@example.org": {
      "user": "<LibreChat user ID>",
      "key": "<that same user's Agent API key>",
      "agent": "<approved agent ID>"
    }
  }
}
```

Only provision an owner-approved JID, user ID, Agent key and agent together.
The API key determines the executing identity. The patched server compares the authenticated owner with the user digest in
the idempotency key before reserving work. A mismatch rejects the request.
Restart after Secret changes. Keep the encryption key stable while jobs are
pending. Revoked or remapped jobs stay suspended for administrator resolution.

## Continuation and failure behavior

The patch assigns new Jabber conversations a reserved UUID prefix and rejects
unresolved parent IDs. The partial unique index allows only one child of each
parent in those conversations, including writes from web pods. Regeneration
and divergent edits are consequently unavailable in linked conversations.
The adapter checks the index and reads the linked user's full parent graph
before each new submission, rejecting ambiguous or unfinished heads. It passes
the assistant message ID, including a web reply, as previous_response_id.
It resolves the separate conversation ID from the durable assistant message.
See [upstream continuation logic](https://github.com/LibreChat-AI/LibreChat/blob/v0.8.9/packages/api/src/agents/responses/persistence.ts).

The index protects persisted history. Concurrent runs may still execute tools
before a conflicting write fails. Use read-only tools for the pilot. A lost
write may need operator intervention in LibreChat recovery. Do not automatically
replay a conflicting turn. Avoid deleting or rewriting linked history.

Pending bodies use Fernet encryption. Routing identifiers, timestamps and
message digests remain queryable. Completed jobs retain deduplication metadata
and remove the body. The key derives from the account, thread and stable inbound
ID. Retries retain the same parent and key. Pending jobs resume on pod restart.
A review request waits for its owner in LibreChat. XMPP send queues do not
guarantee receipt, so an interrupted delivery can be lost or repeated. The web
chat is authoritative. The pod exits on disconnect for Kubernetes restart.

Pilot installation and verification require separate approval. The outstanding
acceptance case is Jabber → web reply → Jabber follow-up → same web history,
including a concurrent reply that cannot create a second stored branch.
