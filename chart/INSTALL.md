# Site values

These examples use the chart root. When installing under a parent chart,
nest them under the dependency name or alias, for example `jarvis`.

## Site identity

Set `branding.name` once, for example `branding: {name: Jarvis}` or
`branding: {name: Donna}`. Use a nonblank string without control characters,
line breaks or surrounding whitespace. The default public
`/branding/site.json` contains only `{"name":"Assistant"}`.

The navigation bar and Chat manifest show the name. Browser tabs use
`<page> | <name>` and Chat uses `Chat | <name>`. Helm supplies the same
name as `SITE_NAME` to the API, onboarding, indexer and scraper. Keep it
out of workload overrides. Remove the obsolete `branding.title` setting.

The stock deployment reads `APP_TITLE` from the
namespace-local `jarvis-chat-branding` ConfigMap. Use one release per
dedicated namespace. Retain the `global.librechat.env` entry in values.yaml
when replacing the list. Remove any independent APP_TITLE override. Set
the footer separately through the native CUSTOM_FOOTER setting.

```yaml
branding:
  name: Donna
  staticIcons: true
workloads:
  fe:
    staticExistingClaim: fe-static
librechat:
  librechat:
    configEnv:
      CUSTOM_FOOTER: "Chat"
```

The claim mounts read-only at `/srv/jarvis/static`. Keep Alfred installers in
`alfred/` for `/static/alfred/`. With `staticIcons: true`, place both trusted
files `branding/logo.svg` and `branding/favicon.svg` on this claim. The FE
mounts each file separately at the same relative path under `/srv/jarvis/`.
Remove manual mounts there and any inline `branding.logo` or `branding.favicon`
values. With `staticIcons: false` the FE uses its bundled icons. All files
on this claim are public. Restart FE pods after replacing files mounted by
subPath and refresh Chat pods for changes to startup settings.

Chat asset routes point to the same icons. The stock LibreChat HTML,
including any initial title, description and image type hints, passes
through unchanged. The native application applies its own runtime settings.
The MCP server ID `jarvis`, headers and `JARVIS_USER_KEY` stay fixed.

## Bundled Elasticsearch

The default `elastic.enabled: true` selects one Elasticsearch resource and
the ECK operator with its CRDs. Set both namespace inputs below to the actual
release namespace. ECK reads literal values. The chart rejects an empty,
broader or mismatched scope. Example for namespace `team-search`:

```yaml
eck-operator:
  managedNamespaces: [team-search]
  webhook:
    namespaceSelector:
      matchLabels:
        kubernetes.io/metadata.name: team-search
  image:
    repository: docker.elastic.co/eck/eck-operator
    tag: "3.2.0"
  imagePullSecrets: [{name: mirror-auth}]
elastic:
  enabled: true
  fullnameOverride: jarvis-search
  version: "9.2.0"
  image: docker.elastic.co/elasticsearch/elasticsearch:9.2.0
```

Replace the operator repository and the full Elasticsearch image including
tag for a mirror. Keep `elastic.version` aligned with the image. An empty
`elastic.image` leaves image selection to ECK. Remove the example pull
Secret for public pulls. For private pulls also supply
`elastic.nodeSets[].podTemplate.spec.imagePullSecrets`. Copy the entire
nodeSets list from values.yaml when changing it, including count (default
three), configuration and claims. Set the storage class under
`volumeClaimTemplates[].spec.storageClassName`.

The API, indexer and scraper use
`http://<elastic.fullnameOverride>-es-http.<release namespace>.svc:9200`
by default. Keep their respective workload Secrets populated with
`ELASTIC_API_KEY` or `ELASTIC_USERNAME` and `ELASTIC_PASSWORD`.
For HTTPS enable the HTTP self-signed certificate by setting
`elastic.http.tls.selfSignedCertificate.disabled: false` and review
`elasticCA`. Keep node transport TLS intact.

The release packages [eck-operator 3.2.0](https://helm.elastic.co/helm/eck-operator/eck-operator-3.2.0.tgz)
including its nested eck-operator-crds 3.2.0 and
[eck-elasticsearch 0.17.0](https://helm.elastic.co/helm/eck-elasticsearch/eck-elasticsearch-0.17.0.tgz).
Keep `eck-operator.installCRDs`, `createClusterScopedResources` and
`webhook.enabled` true. Assign one cluster owner for the ECK CRDs, cluster
RBAC and validating webhook. Namespace scoping limits reconciliation and
admission. The operator still has cluster RBAC. Avoid overlapping operators
and duplicate chart dependencies. Review ownership before upgrades or
pruning. Upstream annotates CRDs with `helm.sh/resource-policy: keep`.

For Argo CD allow the target namespace, chart source and namespaced
resources including `elasticsearch.k8s.elastic.co/Elasticsearch` in the
AppProject. Allow these cluster resources in `clusterResourceWhitelist`
and grant the sync identity corresponding Kubernetes permissions, including
permission to grant the operator's RBAC rules.

| API group | Kind |
| --- | --- |
| apiextensions.k8s.io | CustomResourceDefinition |
| rbac.authorization.k8s.io | ClusterRole, ClusterRoleBinding |
| admissionregistration.k8s.io | ValidatingWebhookConfiguration |

Include CRDs and Elasticsearch in the same initial Argo sync for API
discovery. The CRDs are templated resources. A direct Helm client that
requires discovery before applying templates needs the APIs established
first. Coordinate CRD ownership before using that installation path.

For existing external search set `elastic.enabled: false` and provide
`externalElasticUrl` and any required `elasticCA` settings as in
site.example.yaml. This omits both dependencies and the nested CRDs.
