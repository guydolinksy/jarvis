# Personal prompts and owner inference

The original onboarding conversation keeps its original prompt. Each new channel conversation belongs to the verified LibreChat owner and starts with fresh history. It uses the owner’s encrypted personal system prompt when present, otherwise the prompt copied at onboarding. Required safety instructions remain in effect. Users can clear their prompt in Settings to restore the preset for future chats. Give the onboarding worker read access to Jarvis `user_prompts` without access to user keys.

Set `ownerLLM.models` to a nonempty list of approved LiteLLM aliases. The chart sets onboarding’s `LIBRECHAT_MODEL` to the first alias (default `gpt-4o-mini`) and `LIBRECHAT_ENDPOINT` to `JarvisLiteLLM`. Remove obsolete model and endpoint overrides from the onboarding Secret. The chart adds this custom endpoint alongside other configured providers and disables model discovery. Restart LibreChat after changing the model list.

## Direct LiteLLM access

Set `ownerLLM.baseURL` to the trusted OpenAI-compatible HTTP or HTTPS base, including the path expected by LiteLLM (for example, `https://litellm.site.invalid/v1`). LibreChat sends inference directly to this URL using `apiKey: user_provided`. The endpoint name `JarvisLiteLLM` must match the credential name used by the backend. Keep the Jarvis MCP bearer and user header on the MCP connection only. Allow LibreChat egress to the configured Jarvis and LiteLLM ports. Add a workload-specific egress rule for a custom port.

## Private Jibre token service

Only the BE API and onboarding worker receive both private origins. `JIBRE_URL` points to the release’s Jibre Service on TCP 8000. `LIBRECHAT_API_URL` points to the release’s `-librechat-api` ClusterIP on TCP 3091. Neither port belongs on a public gateway or Ingress. Keep the regular LibreChat UI on its own port.

The backend authorizes each operation before requesting a credential from `POST /v1/token`. Jibre checks the unique OpenID subject and owner, then issues a single-use opaque token valid for 60 seconds for either key management or chat. Only the private LibreChat extension consumes it. This is a deployment-specific authorization mechanism. It does not grant a browser session or general access to LibreChat’s UI. Treat the API and onboarding worker as trusted callers and never log authorization headers, keys or request bodies.

Set a dedicated random `JIBRE_TOKEN` of at least 32 characters in the API Secret. Jibre reads the token from that API Secret and only the MongoDB URI from the existing LibreChat Secret. The URI must select the LibreChat database. Jibre needs to read users, insert hashed grants and maintain the TTL index on `jibre_grants`. LibreChat must be able to consume those grants atomically. Keep JWT signing keys and credential encryption keys exclusively in LibreChat. Secret names and key selectors are documented in [site configuration](helm-deployment.md).

## Deployment and upgrades

The chart mounts the Jibre-owned `jibre/jibre-auth.cjs` read-only into the pinned LibreChat API process via `NODE_OPTIONS`. Preserve the `jibre-auth` volume and mount alongside the uploads volume when overriding subchart lists. Restart all LibreChat replicas after changing the module. Review the extension against each new LibreChat release. Compose mounts the source directly. CI bundles it in the staged Helm package. For an unpackaged chart, supply `--set-file jibreAuthSource=jibre/jibre-auth.cjs` from the project root.

Use a NetworkPolicy-capable CNI. Allow only this release’s API and onboarding pods to reach ports 8000 on Jibre and 3091 on LibreChat. Preserve both destinations in custom egress rules. Jibre retains its own policy when `network.enabled` is false. With site-managed policies, restrict the private LibreChat listener before deploying. Ensure no other policy widens access. Use encrypted pod-to-pod transport for bearer tokens and key synchronization.

Before switching, reconcile any pending or uncertain turns from the old queue. Deploy compatible BE, Jibre and LibreChat components together. The backend manages per-owner credentials and sends channel messages through the private listener. Automated turns use the restricted `jarvis-inbound` MCP server at `/api/mcp/inbound`. Keep interactive MCP credentials separate from delegation. See [channel delivery](channel-routing.md) for receipt handling.

[Back to the deployment overview](../README.md#deployment)
