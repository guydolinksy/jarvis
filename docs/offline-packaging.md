# Offline packaging and image pins

BE, FE, [MCP](../chart/charts/mcp/values.yaml), Jibre, GS and the six Jarvis connector images (Slack, Jabber, Mattermost, Teams, Telegram and email) are pinned in their own vendored subcharts under `chart/charts/<component>/values.yaml`. The API, onboarding worker, indexer and scraper share the BE image. CI synchronizes all eleven image pins with their chart metadata and parent dependency versions, even when connectors are disabled. Keep these directories when packaging. The parent templates use the same connector conditions as Helm so disabled connectors create no resources. The messaging platforms themselves are external services and are never installed by this chart.

On a connected build machine, CI resolves the pinned LibreChat and ECK dependencies before packaging. Transfer the resulting self-contained Helm archive and all enabled images separately through the site's approved process. Mirror the Jarvis images, LibreChat, Elasticsearch, the [ECK operator](../README.md#bundled-elasticsearch) and any enabled auxiliary images. The Helm archive contains manifests, not container layers. Do not run dependency resolution in the isolated network.

For bundled storage, mirror `rustfs/rustfs:1.1.0` and `rustfs/rc:v0.1.40` under
`global.imagePrefix`. These upstream images are pinned separately in
[storage values](../chart/values.yaml) as `storage.rustfs.image` and
`storage.rustfs.clientImage`. The storage init containers reuse the BE image.
The packaged chart includes the bootstrap script. With `storage.externalSecret`,
omit both RustFS images and provide reachable S3 and STS services inside the site.

Provision [separate Secrets and restricted search keys](helm-deployment.md#import-storage-and-search)
at the destination. Keep credentials outside the archive. Allow the API, indexer
and scraper to reach storage and `jarvis-imports-v2`. Size the bucket and search
storage for the configured retention period (90 days by default) and reserve
additional capacity for permanent personal files. Leave bucket expiry disabled.

For email, mirror `jarvis-email` at the [pinned tag](../chart/charts/email/values.yaml) and provide access to the configured IMAPS and SMTPS servers. The mail servers remain external to the chart.

For Telegram, mirror `jarvis-telegram` at the [pinned tag](../chart/charts/telegram/values.yaml). The image runs the Jarvis connector only. Leave `telegram.enabled` at its default of `false` if either BE or the Telegram connector cannot reach `api.telegram.org` over HTTPS. At connected sites, configure [Telegram egress and service credentials](connector-networking.md#telegram-private-messages) before enabling it.

[Back to the deployment overview](../README.md#deployment)
