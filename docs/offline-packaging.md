# Offline packaging and image pins

BE, FE, Jibre, GS and the four Jarvis connector images are pinned in their own vendored subcharts under `chart/charts/<component>/values.yaml`. The API, onboarding worker, indexer and scraper share the BE image. CI synchronizes all eight image pins with their chart metadata and parent dependency versions, even when connectors are disabled. Keep these directories when packaging. The parent templates use the same connector conditions as Helm so disabled connectors create no resources. The messaging platforms themselves are external services and are never installed by this chart.

On a connected build machine, CI resolves the pinned LibreChat and ECK dependencies before packaging. Transfer the resulting self-contained Helm archive and all enabled images separately through the site's approved process. Mirror the Jarvis images, LibreChat, Elasticsearch and any site-managed operator or auxiliary images. The Helm archive contains manifests, not container layers. Do not run dependency resolution in the isolated network.

[Back to the deployment overview](../README.md#deployment)
