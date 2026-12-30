# Jarvis release

## Publish from PyCharm

Select **Jarvis CI** and click **Run** after configuring the Alfred builders and authenticating Docker and Helm as described below. The shared configuration in `.run/Jarvis_CI.run.xml` runs `./ci/release.sh` from the project root with no arguments. This builds Alfred for macOS, Linux and optionally Windows, publishes eleven images (BE, FE, Jibre, GS, MCP and six connectors) and the Helm chart, then updates the source versions.

### Alfred desktop packages

Configure the Mac release runner and the native builders described in the [Alfred build instructions](../alfred/README.md). Publish runs `bash alfred/build-release.sh VERSION OUTPUT_DIR` using the upcoming Jarvis chart version. For example, version `0.1.1` produces these files in `dist/alfred/` under the repository root.

- Windows — `Alfred-Setup-0.1.1.exe`
- macOS — `Alfred-0.1.1.dmg`
- Linux — `alfred-linux-0.1.1`

Run Publish on macOS. Linux builds in Docker by default, or on the SSH host in `ALFRED_LINUX_BUILDER`. Set `ALFRED_WINDOWS_BUILDER` to a Windows SSH host to include Windows. When it is unset or empty, Publish reports the skip and leaves the previous Windows installer and link untouched. A configured builder failure or a missing or empty required package stops CI before any image or chart push. The `--test` mode skips desktop packaging.

CI checks fresh build outputs before updating `dist/alfred/` and retains older versions. Each versioned file has a relative symlink with its stable download name (`Alfred-Setup.exe`, `Alfred.dmg` or `alfred-linux`). The skill JSON keeps the same download URLs across releases.

Only Compose mounts the repository's `dist/` directory into FE for `/static/`. Helm serves `/static/` from a persistent volume. After publication, set `STATIC_MOUNT` to a writable mount of that volume and run `rsync -rl dist/ "$STATIC_MOUNT/"` from the repository root. Preserve symlinks and omit `--delete` to retain files absent from the local tree. CI leaves the volume and FE image independent of the local mount.

## Local test

For a non-publishing run, use `./ci/release.sh --test` in a terminal.

The test builds local images under `jarvis-ci.local/`, downloads chart dependencies, packages the staged chart and reads its metadata. It leaves the images in Docker and removes the temporary chart on exit. It skips pushes and source pin updates. No release destination is required.

## Publish

Run from the project root in a clean, private checkout with Bash, tar, Docker with BuildKit and Buildx support for named build contexts, Helm 3.12+ and Mike Farah yq v4. The Docker CLI and daemon need to support both `docker image inspect --platform` and `docker push --platform`. Configure the builder to run Linux AMD64 stages natively or through emulation, including on Apple Silicon. Authenticate Docker and Helm separately using the runner's credential store. Grant push access to the eleven image repositories and the chart repository, plus read access to upstream dependencies. Keep secrets and private site values outside the chart and build contexts.

### Docker Hub and private registries

Run these commands on the connected release machine after confirming repository visibility and write access.

```bash
docker login docker.io
helm registry login registry-1.docker.io
./ci/release.sh
```

The default release publishes the Helm chart to `oci://registry-1.docker.io/guydo/jarvis`. Docker images go to `docker.io/guydo/` with repository names `jarvis-be`, `jarvis-fe`, `jarvis-jibre`, `jarvis-gs`, `jarvis-mcp`, `jarvis-slack`, `jarvis-jabber`, `jarvis-mattermost`, `jarvis-teams`, `jarvis-telegram` and `jarvis-email`. The staged chart uses that same image prefix. Each repository has its own version tags.

Override `DOCKERHUB_NAMESPACE` to change the Docker Hub account or `IMAGE_PREFIX` to change only the image destination (include the trailing slash). Setting `CHART_OCI` adds another chart destination, excluding the chart name and trailing slash. CI publishes there first and to Docker Hub second. Source versions advance only after both succeed. If the second push fails, reconcile the first destination before retrying.

For an OCI registry, `CHART_OCI` accepts `oci://` or `https://` for verified TLS, or `http://` for plain HTTP. The latter selects Helm’s `--plain-http` for that target only and requires a Helm version supporting that flag. HTTP exposes registry credentials and content in transit. Docker image references use a scheme-free `IMAGE_PREFIX`. The Docker daemon controls registry transport. CI leaves application endpoint schemes unchanged.

For private-only releases, explicitly disable Docker Hub and provide both destinations:

```bash
DOCKERHUB_NAMESPACE='' IMAGE_PREFIX=images.example.org/team/images/ CHART_OCI=oci://registry.example.org/team/charts ./ci/release.sh
```

Use a writable local repository for chart publication. Use remote caches for pulls only. To retrieve the private chart, set `VERSION` to the chart version printed by CI and run the following commands.

```bash
helm registry login registry.example.org
helm pull oci://registry.example.org/team/charts/jarvis --version "${VERSION:?Set the published chart version}"
```

Transfer the resulting chart archive and separately mirrored images into the isolated network.

### Release behavior

Both release and `--test` build all eleven service images with `docker buildx build --platform linux/amd64 --load`. CI inspects every loaded tag and stops before the first push if any image is missing or reports another OS or architecture. Publication uses `docker push --platform linux/amd64` for each tag, publishing only that platform. Alfred desktop packages follow their own builder settings.

CI builds BE with `--target production` so the image contains a copy of the source. Source mounts and live reload are for Compose development only. The published chart pins BE to the exact `X.Y.Z` tag pushed by that release in `charts/be/values.yaml`. Enable immutable release tags in the registry to prevent replacement of the image behind that pin.

Slack, Jabber, Mattermost, Teams, Telegram and email build from the repository root with `--file "connector/$component/Dockerfile" .`. GS uses `--file gs/Dockerfile .` with the same root context so each build can copy its source and `common/`. BE and Jibre use their own directories with `--build-context common=./common`. FE uses its own directory. CI builds `jarvis-mcp` from `mcp/Dockerfile` with context `./mcp` and reads its repository and tag from `chart/charts/mcp/values.yaml`. The shared package ships inside its consumers’ images.

BE also uses `--build-context alfred_connector=./connector/alfred` to bundle the Alfred connector as a Python module. The connector has no separate server image.

CI reads the GS repository and tag from `chart/charts/gs/values.yaml` and releases `jarvis-gs` even when GS is disabled. The script increments each component's image.tag independently by one patch (0.1.9 becomes 0.1.10). For example, the initial `jarvis-email:0.1.0` pin in `chart/charts/email/values.yaml` produces `jarvis-email:0.1.1` on the next release. All eleven use `chart/charts/<component>/values.yaml`. Keep each subchart version, appVersion and parent dependency version aligned with its image tag. CI publishes all six connector images and packages their subcharts even when deployment is disabled. Their deployment flags `slack.enabled`, `jabber.enabled`, `mattermost.enabled`, `teams.enabled`, `telegram.enabled` and `email.enabled` default to false. The messaging platforms remain external. Each image has a repository relative to the prefix and a plain X.Y.Z tag. The parent chart increments its own patch independently. The BE image also serves the indexer and scraper.

After all image pushes succeed, CI changes the staged pins, resolves Helm dependencies and packages the chart. Both release and `--test` check the final archive for the nested `eck-operator-crds` chart at the pinned operator version and for the Elasticsearch API group in its YAML manifests. A failed check stops chart publication and leaves source pins untouched. Successful publication updates local chart metadata, all eleven subchart pins and any existing Chart.lock. Persist these changes in source control before the next release. The script does not commit, deploy or run checks against a cluster.

Serialize releases across CI runners. The directory lock only protects one checkout. A failed push can leave images in the registry. Before retrying, reconcile any uploaded tags with the intended source and registry immutability rules. If upload status is uncertain or a concurrent edit prevented local updates, check the published chart version and reconcile pins from that package before retrying. Never overwrite another release. After a hard kill, inspect ci/.release-lock for recovery files and remove it only after confirming no release is active and recovering any needed edits.

For air-gapped sites, run the release on a connected runner. The chart package includes Helm dependencies. Transfer the package and mirror the eleven images and all upstream workload images separately. Override global.imagePrefix and the upstream image settings in site values to point to the internal registry. Enabling Telegram requires outbound HTTPS access to `api.telegram.org` for long polling and delivery.
