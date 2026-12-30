# Optional code execution

With `codeExecution.mode` omitted or set to `disabled`, agents can still
call authorized MCP tools directly. Run Code and programmatic tools are
unavailable. The release renders no interpreter resources, package job,
credentials, connections or BE mode variable. Other mode names fail rendering.

With `nsjail` or `microvm`, LibreChat v0.8.9 offers Run Code and lets agents
use selected tools programmatically. The chart preserves the other default
capabilities or those supplied in `chatConfig.endpoints.agents.capabilities`.
One selector controls both capabilities, the private services and BE.
Leave code API variables out of general environment overrides and Secrets.

## Prepare the site

Use a NetworkPolicy-capable cluster and trusted internal transport. Only
LibreChat can call the private code API on TCP 3112. The worker uses a
dedicated Redis queue and sends signed jobs to the runner. Runner network
access is limited to DNS and the egress gateway. The gateway mediates file
and tool operations. There is no public interpreter route. If the site's
own policies isolate LibreChat while `network.enabled` is false, allow
egress to this release's `code-api` pods on TCP 3112.

Jarvis templates implement the private services directly, following
[Code Interpreter v1.29.6 and chart 0.3.3](https://github.com/LibreChat-AI/code-interpreter/tree/v1.29.6/helm/codeapi).
Do not install a second chart. For isolated sites, pre-stage Redis and the
API, worker, files, tools, gateway and selected runner images from
[values.yaml](values.yaml) alongside the normal release dependencies.
The official GHCR images use the [last image build before the release](https://github.com/LibreChat-AI/code-interpreter/compare/32d24b9eb23ce9ed8d172c801709b42295d10cf8...v1.29.6).
Set full references under `codeExecution.images` for mirrors or digest pins.
These references bypass `global.imagePrefix`. Set `codeExecution.imagePullSecrets`
for private registries. Each site supplies its own images and package media.
Installation runs no package downloader.

Create a dedicated Secret in the release namespace. Its name defaults to
`jarvis-code` and can be set through `codeExecution.existingSecret`.
Use separate Ed25519 pairs and independent random credentials. Each pod
receives only the individual keys it needs.

| Secret keys | Contents |
| --- | --- |
| `CODEAPI_JWT_PRIVATE_KEY`, `CODEAPI_JWT_PUBLIC_KEY` | PKCS#8 private PEM for LibreChat and matching SPKI public PEM for the API. Use a fresh pair independent of sign-in. The key ID is `jarvis-code`, issuer `librechat`, audience `codeapi`. |
| `CODEAPI_EXECUTION_MANIFEST_PRIVATE_KEY`, `SANDBOX_EXECUTION_MANIFEST_PUBLIC_KEY` | Second Ed25519 pair for worker and runner. Store as single-line base64 DER (PKCS#8 and SPKI) inside the Secret values. |
| `CODEAPI_INTERNAL_SERVICE_TOKEN`, `CODEAPI_EGRESS_GRANT_SECRET`, `REDIS_PASSWORD` | Three independent random secrets, each at least 32 random bytes encoded as hex. Confine these to interpreter services. |
| `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` | Dedicated RustFS/S3 user and password for the file server. These are upstream variable names. Keep root and Jarvis personal storage credentials separate. |

With [bundled RustFS](STORAGE.md), the existing bootstrap Job creates a
private `jarvis-code` bucket and limits the new user to it. For external S3
(`storage.externalSecret` set), pre-create a separate private bucket and
grant its user the [same bucket and object permissions](files/code-storage.sh).
Set `codeExecution.externalS3.host` to the TLS hostname without scheme or
port, `port` (default 443), `region`, `bucket` and `to` (a list of Kubernetes
NetworkPolicy peers restricted to that endpoint). Use a certificate trusted
by the upstream file server.

## Choose one runner

For operator-trusted NsJail workloads, prepare an existing PVC in the
release namespace **before enabling execution**. Copy the complete package
tree for the runner architecture and version to its root. Preserve executable
bits and symlinks. Include python, node, bun and bash directly under the
root. The upstream direct launcher overlays /pkgs from /host-packages,
so the same claim is mounted read-only at both paths. There is no package
initialization Job. Nodes need cgroup v2 and permission for the upstream
namespace and mount capabilities, including SYS_ADMIN, SYS_PTRACE and
NET_ADMIN. NsJail shares the host kernel. The default seccomp setting is
Unconfined. To use a Localhost profile, have the node administrator install
the [upstream profile](https://github.com/LibreChat-AI/code-interpreter/blob/v1.29.6/helm/codeapi/templates/seccomp-profile.yaml)
as a root-owned file readable by the container runtime on every eligible
node. Set `codeExecution.nsjailSeccompProfile: profiles/nsjail.json` relative
to the kubelet seccomp directory (usually /var/lib/kubelet/seccomp).
The chart does not write to the nodes. A missing selected profile prevents
the pod from starting. MicroVM uses RuntimeDefault.

```yaml
codeExecution:
  mode: nsjail
  packagesClaim: interpreter-packages
```

For hardware isolation, select nodes with accessible /dev/kvm and allow
the character-device mount. Match `kvmGid` to the node's device group.
The microVM runner includes its runtime in the image and uses no package PVC.

```yaml
codeExecution:
  mode: microvm
  runnerNodeSelector:
    example.org/kvm: "true"
  kvmGid: 108
```

The queue uses a single Redis StatefulSet with a 1Gi claim by default.
Adjust `codeExecution.redisSize` and `storageClass` before installation.
Use a versioned Secret name when rotating credentials and coordinate the
rollout of both sides of each key pair. Disabling removes interpreter
workloads and rules. Kubernetes retains the queue claim by default.
The prepared PVC, existing Secret and stored bucket objects remain under
operator control. Drain pending work before disabling or changing runners.
