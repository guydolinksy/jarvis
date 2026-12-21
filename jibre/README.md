# Jibre

Jibre issues single-use credentials for the backend API and onboarding worker.
These callers are trusted to authorize each operation against current owner
and routing state. Possession of the service secret permits requesting grants
for existing OIDC owners. Never expose either listener through ingress or a UI.
Use network isolation and encrypted transport between hosts.

## Configuration

Build from the repository root with `docker build --build-context common=./common -t jibre ./jibre`.
The named context supplies `jarvis-common` for the grant document and TTL index.
For local Python development, install it alongside Jibre's requirements with
`python -m pip install -r jibre/requirements.txt ./common`.

Run the image on port 8000. Inject JIBRE_TOKEN (a random
service secret of at least 32 bytes) and MONGO_URI (the Chat database URI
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

- keys permits GET /api/keys?name=LiteLLM, PUT /api/keys with name
  LiteLLM, value containing a JSON-encoded apiKey object and expiresAt
  null, or DELETE /api/keys/LiteLLM.
- chat permits POST /api/agents/chat/LiteLLM for an existing owned
  conversation with a matching unbranched head and a configured key.
  The listener derives model and prompt from the conversation and limits MCP
  selection to workspace-inbound. BE owns delivery receipts and reconciliation.
  A concurrent interactive append can race the final history check.

Mongo stores only the bearer digest and grant metadata. Redemption atomically
deletes the matching unexpired grant before native execution. TTL cleanup is
independent of enforcement. Delete an outstanding grant to revoke it.
Rotating JIBRE_TOKEN stops new issuance with the old secret. Existing grants
still expire within 60 seconds. Never log authorization headers or bodies.
There are no refresh tokens, session writes, direct provider key writes or
turn queue consumers. Reconcile any old in-flight deliveries before cutover.

## Existing conversations and keys

Deploy the backend, Chat configuration and listener together. Interactive
sessions use `workspace`. The private listener permits only `workspace-inbound`.
Pause inbound delivery and reconcile in-flight turns before switching.

The listener rejects conversations using the previous endpoint and never falls
back to an old key. Sync each owner's key under `LiteLLM` through the native key
API. Before resuming delivery, confirm the mapped conversation uses `LiteLLM`
for the same owner and tenant. Leave incompatible mappings paused until an
authorized transition preserves their history and message head. Jibre does
not rename, delete or copy existing records.

## Account deletion

Only the trusted backend may call `DELETE /v1/users` with the service bearer.
Keep port 8000 private. This credential now authorizes permanent deletion.
Grant the service database permissions to update and remove users and delete
sessions and records in the collections listed in `OWNER_FIELDS` and `jibre_grants`.

The backend must authorize and confirm the administrator request, block
re-enrollment, stop jobs and drain in-flight work before calling this route.
Send the verified OIDC `subject` and `owner_id` (lowercase Chat ObjectId string
or explicit null if unbound). A unique OpenID match is required for deletion.
A mismatched binding or ambiguous subject returns 409. A missing account
returns 204 unless the supplied ID belongs to another account.

Jibre bans and disables the account, revokes grants, removes directly owned
MongoDB records and deletes the user last. Retry 503 or interrupted requests
with the same binding. A 204 covers that scoped sweep only. Issuance and
redemption recheck owner activity but cannot cancel already admitted writes.
The service does not purge external blobs, search indexes, caches, shared
agents or collaborative resources. It does not remove external identities.
Verify collection names and ownership fields against the deployed Chat schema
before rollout. Unrecognized collections and records without a matching
owner field are left intact.

### Local Chat files

Set `LIBRECHAT_API_URL` on Jibre to the private Chat origin on port 3091.
Keep both shared Linux mounts on every Chat replica at `/app/uploads` and
`/app/client/public/images`. Jibre needs no volume access. Chat needs write
access and permission to read `/proc/self/mountinfo`.

After disabling the user and revoking sessions and grants, Jibre calls
`DELETE /internal/owner-storage` with a separate one-use bearer valid for
60 seconds. Chat consumes its digest on the disabled user and derives both
directory names from the database ObjectId. It accepts no caller-supplied
path. Missing owner directories are safe to retry. Missing mounts, symlinked
owner directories, nested mounts or filesystem errors block completion with
503. The account remains disabled for retry. Files outside those two owner
directories, including shared assets and remote storage, are outside this
cleanup contract.
