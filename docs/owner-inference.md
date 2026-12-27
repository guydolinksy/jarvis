# Personal prompts and owner inference

The original onboarding conversation keeps its original prompt. Each new channel conversation belongs to the verified LibreChat owner and starts with fresh history. It uses the owner’s encrypted personal system prompt when present, otherwise the prompt copied at onboarding. Required safety instructions remain in effect. Users can clear their prompt in Settings to restore the preset for future chats. Give the onboarding worker read access to Jarvis `user_prompts` without access to user keys.

Set `ownerLLM.models` to a nonempty list of approved LiteLLM aliases. The chart sets onboarding’s `LIBRECHAT_MODEL` to the first alias (default `gpt-4o-mini`) and `LIBRECHAT_ENDPOINT` to `LiteLLM`. Remove obsolete model and endpoint overrides from the onboarding Secret. The chart adds this custom endpoint alongside other configured providers and disables model discovery. Restart LibreChat after changing the model list.

## Direct LiteLLM access

Set `ownerLLM.baseURL` to the trusted OpenAI-compatible HTTP or HTTPS base, including the path expected by LiteLLM (for example, `https://litellm.site.invalid/v1`). LibreChat sends inference directly to this URL using `apiKey: user_provided`. The endpoint name `LiteLLM` must match the credential name used by the backend. Allow LibreChat egress to the configured Jarvis and LiteLLM ports. Add a workload-specific egress rule for a custom port.

## Private Jarvis MCP connection

Onboarding configures a personal Jarvis credential in the owner’s LibreChat account. LibreChat uses it for Jarvis tools. Keep this credential separate from the personal LiteLLM key and the short-lived LibreChat JWT issued by Jibre. No shared service token or identity header is required.

Configure the stock LibreChat server entry as follows for Compose. In Helm, use the release’s internal MCP Service hostname.

```yaml
mcpServers:
  jarvis:
    type: streamable-http
    url: http://mcp:8000/api/mcp
    startup: false
    serverInstructions: true
    headers:
      Authorization: 'Bearer {{JARVIS_USER_KEY}}'
    customUserVars:
      JARVIS_USER_KEY:
        title: Jarvis personal credential
        description: Managed by Jarvis during onboarding.
```

Build `jarvis-mcp` from `./mcp/Dockerfile` with context `./mcp`. The private `mcp` service exposes `POST /api/mcp` and `GET /health` on port 8000. Only this service handles MCP initialization, ping, notifications, tool listing and tool calls. Keep both the MCP endpoint and the backend’s tool listener off public ingress.

| MCP setting | Value |
|---|---|
| `MONGO_URL` | MongoDB URI with read-only access to `jarvis.mcp_credentials` |
| `ORG_ID` | Same organization as the backend, defaulting to `default` |
| `JARVIS_URL` | `http://be:8002` in Compose or the release-specific backend Service on port 8002 in Helm |
| `LIBRECHAT_URL` | Same value as the backend uses to validate an optional `Origin` header |

Generate each personal credential with `secrets.token_urlsafe(32)` (43 ASCII characters). Store one record per user in `jarvis.mcp_credentials` with the Jarvis UID as `_id`, organization as `org`, 24-hex-character LibreChat ID as `owner`, Boolean `active` and `digest` computed as `sha256(raw_token.encode("ascii")).hexdigest()`. Store no plaintext token in this collection. Enforce unique indexes on `(org, digest)` and `(org, owner)`.

For every MCP request, the service requires exactly one bearer and resolves the active credential by organization and digest. It discards caller-supplied identity headers. For tool operations it forwards the same personal bearer to `POST /internal/tools` on the backend’s private port 8002. The JSON body contains the verified `uid`, `owner`, `org` and `operation` (`list` or `call`). Calls also carry the tool `name` and `arguments`.

The backend independently hashes the bearer and checks the active credential, organization, exact owner binding, enrollment and permission flags on every operation. Identity fields alone cannot authorize a request. Successful lists return `{"tools":[...]}` and calls return the tool result under `output`, both with HTTP 200. Failures return safe HTTP errors. The MCP service translates these results into MCP responses.

## Private Jibre token service

Jibre exposes only `POST /v1/token` on the private `JIBRE_URL` origin. Jibre does not authenticate callers. The API or onboarding worker authorizes the operation and sends only the owner's email in the JSON body, without a service bearer.

```json
{"email":"engineer@example.test"}
```

Jibre resolves one active owner by indexed email lookup in LibreChat MongoDB. If the account is missing, Jibre creates it before issuing the token. Activation can configure the personal LiteLLM key before first sign-in. It returns a native signed LibreChat access token, the account ID and its lifetime.

```json
{"access_token":"<native JWT>","owner_id":"<LibreChat user ID>","expires_in":60}
```

The caller checks the returned owner ID against the expected account before sending the token as a bearer directly to `LIBRECHAT_INTERNAL_URL`. The token can authorize multiple requests during its 60-second lifetime. Treat it as a user credential. Keep it out of logs and persistent storage. Each operation still requires authorization. Token reuse does not make it safe to retry an uncertain chat turn.

Jibre needs MongoDB permissions to read users and insert missing accounts. It stores no grants and forwards no requests. LibreChat serves the native key and chat endpoints using its standard authentication.

## Deployment and upgrades

Give Jibre the LibreChat database URI and the same `JWT_SECRET` used by LibreChat for access tokens. Treat Jibre as a trusted signer. Compromise of that secret permits user impersonation. Rotate it together with LibreChat. Keep refresh and credential encryption secrets exclusively in LibreChat. Never log tokens, authorization headers, keys or request bodies.

Restrict Jibre to the API and onboarding worker. Allow Jibre to reach MongoDB. Allow the API and onboarding worker to reach LibreChat’s regular internal service. Use encrypted transport across hosts. Keep Jibre off public gateways and ingress. See [site configuration](helm-deployment.md).

Deploy the matching API, onboarding worker and Jibre together. Reconcile uncertain turns against saved messages before attempting another operation. See [channel delivery](channel-routing.md).

[Back to the deployment overview](../README.md#deployment)
