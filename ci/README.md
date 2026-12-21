# Jarvis release

## Publish from PyCharm

Select **Jarvis CI** and click **Run** after authenticating Docker and Helm as described below. The shared configuration in `.run/Jarvis_CI.run.xml` runs `./ci/release.sh` from the project root with no arguments. This publishes eight images (BE, FE, four connectors, Jibre and GS) and the Helm chart, then updates the source versions.

## Local test

For a non-publishing run, use `./ci/release.sh --test` in a terminal.

The test builds local images under `jarvis-ci.local/`, downloads chart dependencies, packages the staged chart and reads its metadata. It leaves the images in Docker and removes the temporary chart on exit. It skips pushes and source pin updates. No release destination is required.

## Publish

Run from the project root in a clean, private checkout with Bash, Docker with BuildKit and Buildx support for named build contexts, Helm 3.12+ and Mike Farah yq v4. Authenticate Docker and Helm separately using the runner's credential store. Grant push access to the eight image repositories and the chart repository, plus read access to upstream dependencies. Keep secrets and private site values outside the chart and build contexts.

### Docker Hub and Artifactory

Run these commands on the connected release machine after confirming repository visibility and write access.

```bash
docker login docker.io
helm registry login registry-1.docker.io
./ci/release.sh
```

The default release publishes the Helm chart to `oci://registry-1.docker.io/guydo/jarvis`. Docker images go to `docker.io/guydo/` with repository names `jarvis-be`, `jarvis-fe`, `jarvis-jibre`, `jarvis-gs`, `jarvis-slack`, `jarvis-jabber`, `jarvis-mattermost` and `jarvis-teams`. The staged chart uses that same image prefix. Each repository has its own version tags.

Override `DOCKERHUB_NAMESPACE` to change the Docker Hub account or `IMAGE_PREFIX` to change only the image destination (include the trailing slash). Setting `CHART_OCI` adds another chart destination, excluding the chart name and trailing slash. CI publishes there first and to Docker Hub second. Source versions advance only after both succeed. If the second push fails, reconcile the first destination before retrying.

For an OCI registry, `CHART_OCI` accepts `oci://` or `https://` for verified TLS, or `http://` for plain HTTP. The latter selects Helm’s `--plain-http` for that target only and requires a Helm version supporting that flag. HTTP exposes registry credentials and content in transit. Docker image references use a scheme-free `IMAGE_PREFIX`. The Docker daemon controls registry transport. CI leaves application endpoint schemes unchanged.

For private-only releases, explicitly disable Docker Hub and provide both destinations:

```bash
DOCKERHUB_NAMESPACE='' IMAGE_PREFIX=registry.example.com/team/images/ CHART_OCI=oci://registry.example.com/team/charts ./ci/release.sh
```

Configure an Artifactory OCI remote for Docker Hub with read access to the repository. Use the OCI endpoint shown by Artifactory for that remote and the exact version printed by CI. For example, with repository-path routing:

```bash
helm registry login artifactory.example.com
helm pull "oci://artifactory.example.com/dockerhub-remote/guydo/jarvis" --version 0.1.1
```

Transfer the resulting `jarvis-0.1.1.tgz` and the separately mirrored images into the isolated network. The connected Artifactory cache alone is insufficient for offline installation. See [JFrog OCI repositories](https://docs.jfrog.com/artifactory/docs/oci-repositories).

### Release behavior

CI builds BE with `--target production` so the image contains a copy of the source. Source mounts and live reload are for Compose development only. The published chart pins BE to the exact `X.Y.Z` tag pushed by that release in `charts/be/values.yaml`. Enable immutable release tags in the registry to prevent replacement of the image behind that pin.

GS, Slack, Jabber, Mattermost and Teams build from the repository root with `--file "$component/Dockerfile" .` so each Dockerfile can copy its component directory and `common/`. BE and Jibre use their own directories with `--build-context common=./common`. FE uses its own directory. The shared package ships inside its consumers’ images.

CI reads the GS repository and tag from `chart/charts/gs/values.yaml` and releases `jarvis-gs` even when GS is disabled. The script increments each component's image.tag independently by one patch (0.1.9 becomes 0.1.10). All eight use `chart/charts/<component>/values.yaml`. Keep each subchart version, appVersion and parent dependency version aligned with its image tag. CI publishes all four connector images and packages their subcharts even when deployment is disabled. Their deployment flags `slack.enabled`, `jabber.enabled`, `mattermost.enabled` and `teams.enabled` default to false. The messaging platforms remain external. Each image has a repository relative to the prefix and a plain X.Y.Z tag. The parent chart increments its own patch independently. The BE image also serves the indexer and scraper.

All builds finish before pushes begin. Only after all pushes succeed does the script change the staged pins, resolve Helm dependencies, package the chart and publish it. Successful publication updates local chart metadata, all eight subchart pins and any existing Chart.lock. Persist these changes in source control before the next release. The script does not commit, deploy or run checks against a cluster.

Serialize releases across CI runners. The directory lock only protects one checkout. A failed push can leave images in the registry. Before retrying, reconcile any uploaded tags with the intended source and registry immutability rules. If upload status is uncertain or a concurrent edit prevented local updates, check the published chart version and reconcile pins from that package before retrying. Never overwrite another release. After a hard kill, inspect ci/.release-lock for recovery files and remove it only after confirming no release is active and recovering any needed edits.

For air-gapped sites, run the release on a connected runner. The chart package includes Helm dependencies. Transfer the package and mirror the eight images and all upstream workload images separately. Override global.imagePrefix and the upstream image settings in site values to point to the internal registry.
