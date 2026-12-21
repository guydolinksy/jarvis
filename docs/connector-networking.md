# Connector networking and egress

Helm sets `JARVIS_URL` to `http://<release>-be:8000` for all four connectors. They call BE directly over private HTTP. The chart rejects connector environment overrides for this variable. Public HTTPS terminates at ingress. Restrict `/api/v1/internal/{platform}` to the corresponding connector. Permit GET on that path and POST on its `/channels`, `/inbound` and `/cursor` subpaths. For automatic and repeat Slack and Mattermost onboarding DMs, also permit each connector to GET its own `/outbound` queue and POST to `/outbound/{id}` under the same internal prefix to bind the direct channel before sending. Keep these routes private. Preserve bearer authorization and suppress body and header logging. Slack and Mattermost reuse their scoped JARVIS_WORKER_TOKEN and also need `/api/v1/workers` for mining. Jabber uses JABBER_CONFIG_TOKEN. Teams uses TEAMS_CONFIG_TOKEN for its internal API and a separate TEAMS_MCP_TOKEN for authorized sends. Keep service credentials and identity records out of Helm values.

[Local Compose](../local/README.md#internal-service-urls) sets `JARVIS_URL=http://be:8000` for the same direct connection. No connector needs the browser hostname or credentials for another connector.

Set `network.httpsTo.<workload>` to a list of Kubernetes NetworkPolicy peers for the generated HTTPS rule. Include Slack or Mattermost API destinations for their workers. Allow the Teams connector outbound HTTPS to Microsoft sign-in and Teams services. An isolated cluster without this access can package the image but cannot use the connector. Set `network.xmppTo` to Cisco peers. Empty or omitted lists leave destinations unrestricted on those ports. Generated policies allow each enabled connector to reach the BE pods on the target port. Retain this route in custom policies. A `network.egressByComponent` entry replaces all generated rules for that workload, including DNS and database access.

## Group channel opt-in defaults

Set `<platform>.requireOptInChannels` to a YAML list of strings. Helm passes it to each enabled connector as a JSON array in `REQUIRE_OPT_IN_CHANNELS`. Slack, Jabber and Teams start with empty lists. Mattermost starts with `["town-square", "off-topic"]`. Use this site overlay to clear both entries.

```yaml
mattermost:
  requireOptInChannels: []
```

On group discovery through `/channels`, the connector sends `require_opt_in` for matching channels. The flag defaults to false. It affects initial settings only. Existing user choices and direct messages stay unchanged.

[Back to the deployment overview](../README.md#deployment)
