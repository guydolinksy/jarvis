# Site configuration

1. Copy [the offline example](../chart/site.example.yaml) to a private values file. Set `global.imagePrefix` to the internal registry and project with a trailing slash. For a different layout set a component's `image.prefix`, `image.repository`, `image.tag` and optional `image.pullPolicy`. An empty prefix permits a fully qualified repository. Supply registry credentials via `imagePullSecrets`, `librechat.imagePullSecrets` and each Elastic node set's pod template. Set `librechat.image.registry`, repository and tag separately. Set `elastic.image` to the full mirrored image reference matching `elastic.version`. Helm replaces lists in overlays, so preserve the complete node set when changing it.
2. Configure both ingress resources with controller-specific classes, annotations, TLS, routes and HTTPS origins, or disable them in favor of the site's gateway. Leave the class blank to use the cluster default. Set `publicUrl` for a gateway-managed origin and optionally `ingestUrl` for a separate ingestion route. Preserve /api and / upstream, rewriting at the gateway if necessary. Set LibreChat DOMAIN_CLIENT and DOMAIN_SERVER to its public HTTPS origin. Ensure streaming and HTTPS redirects, and exclude credentials and callback query strings from logs. Replace `network.ingressFrom` with the actual gateway peers. The default permits same-namespace pods only. For site-managed policies disable `network.enabled`. Jibre retains its private policy. To restrict destinations, replace generated rules using `network.egressByComponent`. Explicitly retain required DNS and internal endpoints.
3. Provide a transaction-capable MongoDB replica set with separate Jarvis and LibreChat databases, dedicated principals and encrypted connections. Provide a persistent Redis Streams service with TLS and authentication for LibreChat. Provision a shared ReadWriteMany PVC named jarvis-chat-uploads in the release namespace, writable by LibreChat UID 1000, group 2000. The subchart provisions its own shared image volume. Back up databases and files together with their encryption keys.
4. For bundled search install the [Elastic Cloud on Kubernetes operator and CRDs](https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s/managing-deployments-using-helm-chart) first. The eck-elasticsearch dependency defaults to a private HTTP API. Elasticsearch node transport retains its own TLS. If the site requires HTTPS on the bundled API, set `elastic.http.tls.selfSignedCertificate.disabled: false` to use the ECK certificate. Only HTTPS connections mount a CA bundle. Bootstrap with workloads.be.replicas, workloads.indexer.replicas and workloads.scraper.replicas set to zero if the cluster must exist before issuing keys. Issue scoped API keys for jarvis-v1 with create_index, view_index_metadata, read and write as required by each process, then restore replicas. Never pass the elastic superuser to a workload. For existing search set elastic.enabled=false and externalElasticUrl to a trusted HTTP or HTTPS origin. Set elasticCA.secret and elasticCA.key for a private external CA. Use workload extraVolumes, extraVolumeMounts and env for other private trust bundles.
5. Precreate the following Kubernetes Secrets through the site's secret manager. Keep plaintext out of Helm values and release metadata. Use encryption at rest and restrict access to Secrets and pod exec. Restart affected workloads after rotation.

| Default Secret | Required contents |
| --- | --- |
| jarvis-api, jarvis-indexer, jarvis-scraper, jarvis-onboarding | Each needs MONGO_URL and ENCRYPTION_KEY (same stable Fernet key). Use separate database grants. Supply scoped ELASTIC_API_KEY only to the API and indexer. |
| jarvis-api | Add PRODUCERS as JSON source grants, optional SKILL_CLIENTS per user, JIBRE_TOKEN (at least 32 random characters), HTTP or HTTPS LITELLM_URL for key provisioning and optional LITELLM_MASTER_KEY for provisioning. Supply WORKER_TOKENS (JSON mapping enabled Slack and Mattermost platform names to separate worker tokens), JARVIS_MCP_TOKEN, JABBER_HOSTS (JSON array of trusted XMPP hosts when using Jabber) and MATTERMOST_URL (trusted HTTP or HTTPS origin when using Mattermost). Register the management callback at /api/v1/auth/callback. |
| jarvis-scraper | Add GRAPH_SOURCES as described in the backend configuration. Its producer tokens must match the server grants. |
| jarvis-onboarding | LIBRECHAT_MONGO_URL (including database). In SCIM mode also set DIRECTORY_URL (SCIM v2 base) and DIRECTORY_TOKEN. Grant read access to encrypted user_prompts and channel routes and read/write access to the Jarvis inbound queue. Allow LibreChat replica set transactions with read access to users and read/write access to conversations and messages. |
| jarvis-slack-worker, jarvis-mattermost-worker | Only create the Secret for each enabled platform. Its JARVIS_WORKER_TOKEN must match that platform’s entry in the API WORKER_TOKENS map. Use a unique token per worker platform. |
| jarvis-librechat | JARVIS_MCP_TOKEN (shared with jarvis-api), MONGO_URI, REDIS_URI, CREDS_KEY, CREDS_IV, JWT_SECRET, JWT_REFRESH_SECRET, OPENID_ISSUER, OPENID_CLIENT_ID, OPENID_CLIENT_SECRET, OPENID_SESSION_SECRET, plus any unrelated provider credentials. Keep user and master keys out of the Kubernetes Secret. Jibre reuses only MONGO_URI. Restrict identity-provider access to approved accounts. Keep signing and encryption keys identical on every replica. |

## One OIDC registration

Put `OPENID_ISSUER`, `OPENID_CLIENT_ID` and `OPENID_CLIENT_SECRET` only in
`global.librechat.existingSecretName`. LibreChat loads that Secret. The Jarvis
API reads just the three OIDC keys by reference and the onboarding worker
reads only the issuer. Register both HTTPS callbacks on that client,
`/api/v1/auth/callback` at the Jarvis origin and `/oauth/openid/callback` at
the LibreChat origin. Roll out all affected pods after rotation. The Helm
deployment supplies the registration directly. Jarvis exposes no SSO settings page or configuration API.

Set `oidc.adminGroup` explicitly in every environment. It must match one
entry in the signed ID token’s configured membership array exactly. Use the same top-level claim name in the ID token and UserInfo (default `groups`). Missing or malformed
claims grant no administrator access. Email and onboarding templates cannot
grant administration. For the mock, set
`librechat.librechat.configEnv.OPENID_SCOPE` to `openid profile email`
and include the configured administrator group in the signed ID token.

For SCIM discovery set `oidc.scimManaged: true`. See
[onboarding](onboarding.md) for permissions and discovery behavior.

Secret names and key selectors are in [values.yaml](../chart/values.yaml). Set `workloads.be.secret` and `global.librechat.existingSecretName` for the shared sources. Jibre uses `workloads.jibre.tokenKey` and `workloads.jibre.mongoUriKey`. Set `librechatMcpTokenKey` to the environment key exported by the LibreChat Secret. Slack and Mattermost each use `workloads.<component>.tokenKey`. Jabber uses `workloads.jabber.mcpTokenKey` and `configTokenKey`. For bundled ECK, `elasticCA.bundledSecret` substitutes the cluster name unless `elasticCA.secret` overrides it. See [direct LiteLLM and Jibre setup](owner-inference.md#direct-litellm-access) before upgrading.

## Internal HTTP origins

Ingress terminates public HTTPS. Leave `workerUrl` and `ingestUrl` empty to use private HTTP Services automatically. Overrides accept HTTP or HTTPS. Keep `publicUrl` and LibreChat’s browser origins on HTTPS for links, sign-in and Secure cookies. Configured HTTPS endpoints verify certificates. HTTP exposes credentials and content to network observers.

| Caller | Default private destination |
| --- | --- |
| Enabled Slack, Jabber and Mattermost connectors | BE Service via `JARVIS_URL` |
| Scraper | BE Service via `INGEST_URL` |
| LibreChat | BE Service for both authenticated Jarvis MCP routes |
| API and onboarding | Jibre and the delegated LibreChat listener on port 3091 |
| API | Regular LibreChat Service via `LIBRECHAT_INTERNAL_URL` for skills and Jabber MCP when enabled |
| API and indexer | Bundled Elasticsearch HTTP API when enabled |

Set the transport directly in the URL. LibreChat’s MCP domain restrictions and Kubernetes network policies still apply. If replacing generated network policies, preserve these caller-to-pod routes, DNS and the configured ingress peers. Keep the private delegation port inaccessible from ingress.

Use workloads.NAME.env only for nonsecret strings such as OTEL_EXPORTER_OTLP_ENDPOINT. The chart supplies PUBLIC_URL, INGEST_URL, ELASTIC_URL and the relevant LIBRECHAT_URL. Set workloads.NAME.additionalEgress to Kubernetes egress rules for site-specific ports, including OTLP or custom MCP ports. Standard rules allow DNS and HTTPS to arbitrary destinations for non-frontend processes and selected database, search and XMPP ports by role. Apply a site egress gateway or destination policies for domain-level restrictions. Protect external databases and ECK with site firewall or operator policies. Jarvis service accounts have no API role or mounted token.

After authorization install the transferred archive with `helm upgrade --install "$RELEASE" "$ARCHIVE" --namespace "$SITE_NAMESPACE" -f site.yaml`. Precreate Secrets, claims and any existing service accounts in that same namespace. Per-workload options include serviceAccountName, serviceType, servicePort, serviceAnnotations and ingressFrom. A disconnected site must provide reachable internal equivalents for any selected external integration. Leave unreachable connectors and Graph sources disabled.

[Back to the deployment overview](../README.md#deployment)

## Upgrading an existing installation

For an existing installation, drain outstanding delivery work and reconcile unique data before removing superseded connector Secrets and retained volumes. Replace the previous patched LibreChat image with the approved standard image after cutover. This chart does not delete existing external resources or user history.
