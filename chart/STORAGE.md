# Private storage

Users access their own files through Jarvis MCP. The API, indexer and
scraper share the release's private bucket. Each uses scoped STS sessions.
Onboarding, LibreChat, connectors and the MCP gateway receive no S3 keys.

## Bundled RustFS

Before installation, create two dedicated Secrets in the release namespace.
Use distinct, randomly generated credentials and keep them out of Helm values.

| Value | Default Secret | Required keys |
| --- | --- | --- |
| `storage.rustfs.rootSecret` | `jarvis-rustfs-root` | `RUSTFS_ACCESS_KEY`, `RUSTFS_SECRET_KEY` |
| `storage.rustfs.credentialsSecret` | `jarvis-rustfs-api` | `JARVIS_S3_ACCESS_KEY`, `JARVIS_S3_SECRET_KEY` |

Reserve a regular IAM user exclusively for this release. BE requires that
user's long-lived key pair. Service-account keys and root credentials are
unsuitable for issuing owner-scoped sessions. Only RustFS and its
bootstrap Job read the root Secret. Helm creates a separate connection Secret
with endpoint `http://<release>-rustfs:9000`, region `us-east-1` and bucket
`jarvis-private`. The three workloads read these settings and the dedicated key pair
by individual Secret references.

The single-replica StatefulSet uses a retained ReadWriteOnce claim. Choose
`storage.rustfs.size` and `storage.rustfs.storageClass` at installation. The
defaults are 20Gi and the cluster's default class. Plan backups independently.
Mirror `rustfs/rustfs:1.1.0` and `rustfs/rc:v0.1.40` under `global.imagePrefix`
for isolated sites. Override `storage.rustfs.image` and `clientImage` for other
mirror paths relative to that prefix.

Each Helm revision runs a Job to create the bucket, remove anonymous access,
configure the BE user and attach a policy granting ListBucket and object
GetObject, PutObject and DeleteObject only in that bucket. The Job checks
listing as the BE user. For bundled storage, each of the three workloads
starts an init container using the BE image and the dedicated bucket credentials.
It waits for authenticated HeadBucket access without listing any files. The
gate checks effective access, so existing working credentials can pass during
a routine upgrade while the Job reconciles the same policy. Use Helm's `--wait --wait-for-jobs` and allow time
for volume provisioning. Storage is unavailable until bootstrap succeeds.
For key rotation use versioned Secret names, upgrade the release and revoke
any superseded user after the rollout. In-place Secret edits require restarting
the affected pods and a new bootstrap Job for bundled credentials.

The console is disabled. Use a NetworkPolicy-capable cluster with trusted
in-cluster traffic or mesh encryption. Only the API, indexer, scraper and bootstrap
Job can reach the headless Service on TCP 9000 by default. Enabling
[code execution](CODE-EXECUTION.md) also allows its file server to reach
RustFS using a separate IAM user and bucket. When replacing egress rules, allow
DNS and TCP 9000 to this release's RustFS pods.

## Existing S3 service

Set `storage.externalSecret` to a release-namespace Secret containing all five
keys below. This omits the RustFS workload, bootstrap, local connection Secret
and storage policies. Provision a private bucket with path-style access and
conditional PUT support for `IfMatch` and `IfNoneMatch`. Use a bucket that has
never had versioning enabled so deletion removes the stored data without
leaving older versions.

- `JARVIS_S3_ENDPOINT` — HTTPS S3 origin
- `JARVIS_S3_REGION` — signing region, normally `us-east-1`
- `JARVIS_S3_BUCKET` — bucket name, normally `jarvis-private`
- `JARVIS_S3_ACCESS_KEY`
- `JARVIS_S3_SECRET_KEY`

Two additional keys are optional in the external Secret only.

- `JARVIS_S3_STS_ENDPOINT` — HTTPS STS origin, defaults to the S3 endpoint
- `JARVIS_S3_ROLE_ARN` — role to assume, omitted by default

For external RustFS with same-origin STS, omit both keys and supply a regular
bucket-limited IAM user as above. For AWS, supply both keys. Grant the source
identity permission to assume the role, configure the role to trust that
identity and grant the bucket permissions above to the role. STS must enforce
the inline owner policy on every session. There is no fallback to unscoped
storage access. Keep all storage keys out of general workload Secrets.

Allow both endpoints for the API, indexer and scraper. For custom ports add
scoped rules to `workloads.<component>.additionalEgress` for each of `be`,
`indexer` and `scraper`. Changing providers does not copy objects.

## Imported originals and retention

Users can search imported messages and review them chronologically through
`search_conversations`. The BE verifies current owner and source grants for
each read. Original objects live under `imports-v2/<org digest>/` in the same
bucket, outside the personal workspace. Elasticsearch index `jarvis-imports-v2`
holds searchable content, source identity, grants, object key and timestamps.
MongoDB retains operational state such as credentials and collector checkpoints.
It holds no new imported records, metadata or object references.

Set `recordRetentionDays` to a positive integer, default 90. Helm supplies
`JARVIS_RECORD_RETENTION_DAYS` to the API, indexer and scraper. Each new import
and its search document share the same UTC storage time and expiry, calculated
from storage time regardless of when the source event occurred. The BE indexer
reconciles partial writes and removes expired imports from both stores. Keep
it running. Changing retention does not recalculate previous deadlines.

Keep bucket lifecycle expiry off. Personal files, Morning Brief tasks and
checkpoints have no import expiry. The chart performs no migration, backfill
or removal of legacy data. See the [deployment guide](../docs/helm-deployment.md#import-storage-and-search)
for Elasticsearch permissions.
