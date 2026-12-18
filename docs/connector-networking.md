# Connector gateway and egress

Leave `workerUrl` empty for direct HTTP to the private Jarvis Service. Helm supplies the Service origin in `JARVIS_URL`. Public HTTPS terminates at ingress. Restrict `/api/v1/internal/{platform}` to the corresponding connector. Permit GET on that path and POST on its `/channels`, `/inbound` and `/cursor` subpaths. For automatic and repeat Slack and Mattermost onboarding DMs, also permit each connector to GET its own `/outbound` queue and POST to `/outbound/{id}` under the same internal prefix to bind the direct channel before sending. Keep these routes private. Preserve bearer authorization and suppress body and header logging. Slack and Mattermost reuse their scoped JARVIS_WORKER_TOKEN and also need `/api/v1/workers` for mining. Jabber uses JABBER_CONFIG_TOKEN. Keep service credentials and identity records out of Helm values.

[Local Compose](../local/README.md#internal-service-urls) supplies its private gateway URL and the backend’s private service URLs. Each endpoint uses its configured scheme. No connector needs the browser hostname or credentials for another connector.

Set `network.httpsTo.<workload>` to a list of Kubernetes NetworkPolicy peers for the generated HTTPS rule. Include the gateway only for an HTTPS override, Slack or Mattermost API destinations for their workers and the SCIM endpoint for onboarding. Set `network.xmppTo` to Cisco peers. Empty or omitted lists leave destinations unrestricted on those ports. For a nonstandard gateway port, use `workloads.<connector>.additionalEgress` scoped to the gateway on each enabled connector. A `network.egressByComponent` entry replaces all generated rules for that workload, including DNS and database access.

[Back to the deployment overview](../README.md#deployment)
