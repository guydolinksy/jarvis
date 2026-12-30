# Connector networking and egress

Each deployed worker hosts [trusted workflows and a local protocol adapter](connector-workflows.md). The worker’s session broker uses the MongoDB permissions below. The protocol adapter receives an initialized session or the credential for its operation.

Helm sets `JARVIS_URL` to `http://<release>-be:8000` for all six connectors. They call BE directly over private HTTP. The chart rejects connector environment overrides for this variable. Public HTTPS terminates at ingress. For chat connectors, restrict `/api/v1/internal/{platform}` to the corresponding connector. Permit GET on that path and POST on its `/channels`, `/inbound` and `/cursor` subpaths. For automatic and repeat Slack and Mattermost onboarding DMs, also permit each connector to GET its own `/outbound` queue and POST to `/outbound/{id}` under the same internal prefix to bind the direct channel before sending. Keep these routes private.

Jarvis services use private network paths without service bearer tokens. Only LibreChat should reach the MCP service on port 8000. Only the MCP service should reach BE port 8002. Both check the personal credential. Limit MCP to read-only access to the [credential and turn data](owner-inference.md#tool-invocation-scope) in Jarvis MongoDB, LibreChat MongoDB and LibreChat Redis. Configure network.mcpRedisTo when generating Helm network policies. Only BE and onboarding should reach Jibre. Route public API traffic to the BE listener on port 8001. The internal services trust callers that can reach them. Restrict network access to the intended workloads and keep request bodies and headers out of logs.

Only BE should reach each connector’s private `POST /send` listener on port 8091. Send only the owner ID, configuration ID, channel, text, sender identity (`as`) and reviewed cutoff (`at`). Service chat sends use the bound session. For a credential-backed send the connector resolves the current grant through the worker API and reads the encrypted credential from MongoDB. It rejects disabled, mismatched and expired grants. Give each connector read access to `jarvis.connector_credentials` and only its own `CREDENTIAL_KEY`. Its value matches the corresponding entry in the backend’s `CONNECTOR_CREDENTIAL_KEYS` map. These keys encrypt stored credentials and stay off the wire.

[Local Compose](../local/README.md#internal-service-urls) sets `JARVIS_URL=http://be:8000` for the same direct connection. No connector needs the browser hostname or credentials for another connector.

Set `network.httpsTo.<workload>` to a list of Kubernetes NetworkPolicy peers for the generated HTTPS rule. Include Slack or Mattermost API destinations for their workers. Allow the Teams connector outbound HTTPS to Microsoft sign-in and Teams services. An isolated cluster without this access can package the image but cannot use the connector. Set `network.xmppTo` to Cisco peers. Empty or omitted lists leave destinations unrestricted on those ports. Generated policies allow each enabled connector to reach the BE pods on the target port. Retain this route in custom policies. A `network.egressByComponent` entry replaces all generated rules for that workload, including DNS and database access.

## Email worker

The worker calls BE over private HTTP and reads encrypted credentials from MongoDB. Allow DNS and BE access plus implicit TLS to the configured mail servers. The generated policy permits IMAPS on TCP 993 and SMTPS on TCP 465. Restrict destinations with `network.mailTo` (empty allows any peer on those ports). Match `network.ports.imaps` and `network.ports.smtps` to site ports. For multiple port pairs, add rules under `workloads.email.additionalEgress`. Keep mail settings in Jarvis Admin. Permit inbound traffic on port 8091 only from BE.

## Telegram private messages

Allow both BE and the Telegram connector to reach `api.telegram.org` over HTTPS on TCP 443. BE calls `getMe` when a user requests an optional account link. The connector long-polls for updates and sends messages. When restricting egress, include the Bot API peers in both `network.httpsTo.be` and `network.httpsTo.telegram`. Use a site gateway for hostname restrictions. Keep Bot API request URLs out of logs because the path contains the bot token. No public webhook or ingress route is needed.

BE calls `POST /message` or `POST /onboarding` on the private Telegram Service at port 8000. Jabber and Teams use the same HTTP paths. Each call selects one service account with `X-Jarvis-Config-Id`. Allow only BE to reach that port. Preserve DNS, private BE access and MongoDB egress under custom policies. The connector's `MONGO_URL` grants only `find` on `jarvis.connector_credentials`.

Store `MONGO_URL` and `CREDENTIAL_KEY` in the release namespace Secret `jarvis-telegram-mcp`. Enter each bot token separately in Jarvis Admin. A private message or plain `/start` can enroll a standalone user through Default without domain sign-in. Keep delivery scoped to the verified bot and configuration. See [Telegram onboarding and optional account linking](helm-deployment.md#telegram-private-messages).

## Group channel opt-in defaults

Set `<platform>.requireOptInChannels` to a YAML list of strings. Helm passes it to each enabled chat connector as a JSON array in `REQUIRE_OPT_IN_CHANNELS`. Slack, Jabber, Teams and Telegram start with empty lists. Telegram ignores group updates regardless of this setting. Mattermost starts with `["town-square", "off-topic"]`. Use this site overlay to clear both entries.

```yaml
mattermost:
  requireOptInChannels: []
```

On group discovery through `/channels`, the connector sends `require_opt_in` for matching channels. The flag defaults to false. It affects initial settings only. Existing user choices and direct messages stay unchanged.

[Back to the deployment overview](../README.md#deployment)
