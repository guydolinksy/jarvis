# Jibre

Jibre issues single-use credentials for the Jarvis API and onboarding worker.
These callers are trusted to authorize each operation against current owner
and routing state. Possession of the service secret permits requesting grants
for existing OIDC owners. Never expose either listener through ingress or a UI.
Use network isolation and encrypted transport between hosts.

## Configuration

Run the image from this directory on port 8000. Inject JIBRE_TOKEN (a random
service secret of at least 32 bytes) and MONGO_URI (LibreChat's database URI
including its database name). Scope the database to one OIDC issuer. Jibre
reads users and creates a TTL index and grant documents in jibre_grants.
Only trusted database principals may write grants. No JWT or provider
encryption secret is needed in Jibre.

Mount jibre-auth.cjs read-only at /app/api/jibre-auth.cjs in LibreChat v0.8.9
and append --require=/app/api/jibre-auth.cjs to NODE_OPTIONS. Jibre owns this extension.
Compose mounts it directly and CI bundles it in the staged Helm package. The extension listens on 0.0.0.0:3091 after native routers
and Passport initialize. It depends on that release's Passport strategy
internals. Review the verifier, account projection, middleware and route
mounts before upgrading. Port 3080 remains the interactive API.

## Contract

POST /v1/token with Authorization bearer JIBRE_TOKEN and JSON containing
owner_id (lowercase Mongo ObjectId string), subject (exact OpenID subject)
and purpose (keys or chat). A successful response contains access_token and
expires_in (60 seconds). Errors include 401 for service authentication,
403 for inactive accounts, 409 for ambiguous or mismatched owners, 422 for
invalid input and 503 for database failures.

Use a fresh bearer on port 3091 for each request, without cookies.

- keys permits GET /api/keys?name=JarvisLiteLLM, PUT /api/keys with name
  JarvisLiteLLM, value containing a JSON-encoded apiKey object and expiresAt
  null, or DELETE /api/keys/JarvisLiteLLM.
- chat permits POST /api/agents/chat/JarvisLiteLLM for an existing owned
  conversation with a matching unbranched head and a configured key.
  The listener derives model and prompt from the conversation and limits MCP
  selection to jarvis-inbound. BE owns delivery receipts and reconciliation.
  A concurrent interactive append can race the final history check.

Mongo stores only the bearer digest and grant metadata. Redemption atomically
deletes the matching unexpired grant before native execution. TTL cleanup is
independent of enforcement. Delete an outstanding grant to revoke it.
Rotating JIBRE_TOKEN stops new issuance with the old secret. Existing grants
still expire within 60 seconds. Never log authorization headers or bodies.
There are no refresh tokens, session writes, direct provider key writes or
turn queue consumers. Reconcile any old in-flight deliveries before cutover.
