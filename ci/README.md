# Jarvis release

Run from the project root in a clean, private checkout with Bash, Docker, Helm 3.12+ and Mike Farah yq v4. Authenticate Docker and Helm separately using the runner's credential store. Grant push access to the five image repositories and the chart repository, plus read access to upstream dependencies. Keep secrets and private site values outside the chart and build contexts.

```bash
IMAGE_PREFIX=registry.example.com/team/images/ \
CHART_OCI=oci://registry.example.com/team/charts \
./ci/release.sh
```

Replace the example destinations. IMAGE_PREFIX defaults to global.imagePrefix in chart/values.yaml and requires a trailing slash. The override is embedded in the published chart only. CHART_OCI is required and excludes the chart name, version and trailing slash. Helm appends jarvis and the release version.

Each of be, fe, slack, jabber and mattermost uses its own Dockerfile and directory. The script increments each component's image.tag independently by one patch (0.1.9 becomes 0.1.10). All five use `chart/charts/<component>/values.yaml`. Keep each subchart version, appVersion and parent dependency version aligned with its image tag. The Jarvis connector subcharts ship with every release. Their deployment flags `slack.enabled`, `jabber.enabled` and `mattermost.enabled` default to false. The messaging platforms remain external. Each image has a repository relative to the prefix and a plain X.Y.Z tag. The parent chart increments its own patch independently. The BE image also serves the indexer and scraper.

All builds finish before pushes begin. Only after all pushes succeed does the script change the staged pins, resolve Helm dependencies, package the chart and publish it. Successful publication updates local chart metadata, all five subchart pins and any existing Chart.lock. Persist these changes in source control before the next release. The script does not commit, deploy or run checks against a cluster.

Serialize releases across CI runners. The directory lock only protects one checkout. A failed push can leave images in the registry. Before retrying, reconcile any uploaded tags with the intended source and registry immutability rules. If upload status is uncertain or a concurrent edit prevented local updates, check the published chart version and reconcile pins from that package before retrying. Never overwrite another release. After a hard kill, inspect ci/.release-lock for recovery files and remove it only after confirming no release is active and recovering any needed edits.

For air-gapped sites, run the release on a connected runner. The chart package includes Helm dependencies. Transfer the package and mirror the five images and all upstream workload images separately. Override global.imagePrefix and the upstream image settings in site values to point to the internal registry.
