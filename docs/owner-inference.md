# Personal prompts and owner inference

The original onboarding conversation keeps its original prompt. Each new channel conversation belongs to the verified LibreChat owner and starts with fresh history. It uses the owner’s encrypted personal system prompt when present, otherwise the prompt copied at onboarding. Required safety instructions remain in effect. Users can clear their prompt in Settings to restore the preset for future chats. Give the onboarding worker read access to Jarvis `user_prompts` without access to user keys.

Set `ownerLLM.models` to a nonempty list of approved LiteLLM aliases. The chart sets onboarding’s `LIBRECHAT_MODEL` to the first alias (default `gpt-4o-mini`) and `LIBRECHAT_ENDPOINT` to `LiteLLM`. Remove obsolete model and endpoint overrides from the onboarding Secret. The chart adds this custom endpoint alongside other configured providers and disables model discovery. Restart LibreChat after changing the model list.

## Direct LiteLLM access

Set `ownerLLM.baseURL` to the trusted OpenAI-compatible HTTP or HTTPS base, including the path expected by LiteLLM (for example, `https://litellm.site.invalid/v1`). LibreChat sends inference directly to this URL using `apiKey: user_provided`. The endpoint name `LiteLLM` must match the credential name used by the backend. Keep the Jarvis MCP bearer and user header on the MCP connection only. Allow LibreChat egress to the configured Jarvis and LiteLLM ports. Add a workload-specific egress rule for a custom port.

## Private Jibre token service

Jibre exposes only `POST /v1/token` on the private `JIBRE_URL` origin. The API or onboarding worker authorizes the operation and authenticates to Jibre with `Authorization: Bearer <JIBRE_TOKEN>`. The JSON body contains only the owner's email.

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

Give Jibre a random `JIBRE_TOKEN` of at least 32 characters, the LibreChat database URI and the same `JWT_SECRET` used by LibreChat for access tokens. Treat Jibre as a trusted signer. Compromise of that secret permits user impersonation. Rotate it together with LibreChat. Keep refresh and credential encryption secrets exclusively in LibreChat. Never log tokens, authorization headers, keys or request bodies.

Restrict Jibre to the API and onboarding worker. Allow Jibre to reach MongoDB. Allow the API and onboarding worker to reach LibreChat’s regular internal service. Use encrypted transport across hosts. Keep Jibre off public gateways and ingress. See [site configuration](helm-deployment.md).

Deploy the matching API, onboarding worker and Jibre together. Reconcile uncertain turns against saved messages before attempting another operation. See [channel delivery](channel-routing.md).

[Back to the deployment overview](../README.md#deployment)
