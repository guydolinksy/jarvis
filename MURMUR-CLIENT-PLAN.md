# Alfred desktop client plan

Planning baseline · 17 December 2026

Alfred is the local desktop project alongside Jarvis. The proposed Murmur fork is based on `bashycodes/murmur` for local recording and transcription, proxy access to pluggable local MCP servers, and pluggable local scrapers. It exposes standard MCP to compatible harnesses and can submit scrape results to any ingestion service implementing the contract below.

The upstream project documents a Rust dictation core, Windows Tauri and Android apps, and on-device speech recognition. Windows is the provisional first desktop platform. Two-sided call capture and a macOS desktop shell remain unverified. Confirm the first managed OS and target call app before estimating recording work. Source retrieved 14 December 2026. [Murmur repository](https://github.com/bashycodes/murmur)

## Device pairing during onboarding

This is the planned Alfred sign-in flow. It replaces manual token creation and MCP header setup for the user. Client implementation is deferred.

1. When Jarvis detects a new member of a monitored OIDC group, it resolves the verified user and their private onboarding channel. Jarvis generates a short, random pairing code bound to the organization and immutable OIDC identity.
2. Jarvis sends **one private onboarding message** from the Jarvis account containing the download link for the signed Alfred installer, the pregenerated code, its expiry and instructions to enter it locally. Keep the code separate from the URL. Insert it at delivery time so it stays out of model context, LibreChat history, logs and analytics.
3. The user installs Alfred, opens it and enters the code. Alfred sends the code and a fresh device identity to the trusted Jarvis pairing endpoint over HTTPS. The trusted Jarvis origin comes from the deployment configuration.
4. Jarvis checks the code, expiry and current group eligibility. It atomically consumes the code and registers one device for that user. Concurrent attempts cannot register another device with the same code.
5. Alfred saves the resulting device credential in the operating system’s secure credential store. It uses that credential to obtain separate, short-lived permissions for approved MCP connections and local collectors. Users do not copy API keys or authentication headers.

### Lifecycle and recovery

Jarvis stores a verifier for each outstanding code and maintains device registrations, owner, permissions and revocation state in MongoDB. Rate-limit redemption attempts. Reject expired, reused, revoked or invalid codes. A replacement invalidates the prior unused code. An interrupted registration can be recovered through a fresh code issued to the verified user. Each additional device pairs separately.

Users and administrators can review and revoke individual devices in Jarvis. Check device status and current group grants before issuing or accepting access. Revocation blocks further tool calls and uploads for that device. Removing a platform grant disables its capabilities. Re-pairing requires a fresh code. Code lifetime, retry limits and credential renewal intervals remain deployment decisions.

## Local Jabber import

The independent importer in `../alfred/apps/alfred-jabber` reads selected Cisco Jabber HTML or text exports. It requires no personal XMPP credentials, Cisco server session or access to the active client database. Preview is local. The existing standalone importer uses a manual upload token. The planned Alfred collector obtains an upload-only credential through pairing for `POST /api/v1/alfred/jabber/records`. Jarvis derives the owner from the device registration and checks current Jabber entitlement on every upload. The Jarvis service account handles its own direct messages independently.

Keep this implementation independent of Murmur source pending permission from the upstream rights holder. Do not distribute upstream code.

## Client responsibilities

| Component | Scope |
|---|---|
| Recording | Reuse upstream speech capture and transcription where suitable. Add explicit start and stop actions and visible recording status for the approved call scenario. Keep raw audio local by default. Approve transcript transfer separately. |
| MCP proxy | Expose standard remote MCP endpoints reachable from the agent runtime. Authenticate incoming requests, authorize access to local capabilities, route to the selected plugin, and handle the plugin’s own authentication. |
| Local scrapers | Run approved collectors against endpoint-accessible apps, exports, or files. Each scraper declares its configuration, source scope, permissions, and checkpoint behavior. Persist checkpoint and pending upload state locally. |
| Onboarding | Enter the code from the Jarvis onboarding message once on each device. Alfred handles registration, credential renewal and authorization for configured plugins and collectors. |

## Planned APIs and plugin contracts

The transport and ingestion field names below are proposals. Each interface can be used independently.

### Agent harness → Alfred MCP proxy

- Pairing registers the device’s approved MCP endpoints with Jarvis. The harness obtains short-lived authorization for the user, device and permitted tools. The device credential stays on the device.
- Alfred verifies authorization before tool discovery and invocation, enforces local capability policy and uses each plugin’s own authentication when required. Pairing does not grant access to unrelated third-party accounts or override OS permissions.
- Use standard MCP over HTTPS with Streamable HTTP for the proposed pilot. Confirm a trusted network path between the runtime and Alfred. If the device is offline, report unavailability. An expired request requires a fresh call.

### Alfred proxy → local MCP plugin

Use standard MCP over the plugin’s supported transport, such as local `stdio` or loopback HTTP. A plugin declares its identity, version, supported transport, required permissions and capabilities. Alfred controls which plugins can run and which capabilities each endpoint exposes.

### Local scraper → ingestion API

- **Proposed route** — `POST /api/v1/ingest` over HTTPS. For Jarvis, Alfred obtains a producer credential scoped to the paired user, device and approved source. Supply it in the authentication header. This credential is separate from credentials for serving MCP or accessing a local source.
- **Request** — A JSON message containing `source_id`, `record_id`, `source_version`, `operation` (`upsert` or `delete`), and `provenance`. Upserts include `access` and either `content` or an approved `artifact_ref`. Hold content whose permissions cannot be established.
- **Response and retries** — Advance the local checkpoint after acceptance or duplicate acknowledgment. Retry temporary failures with the same source, record, and version identity. Surface permanent validation or authorization failures. Use stable versions and send permission changes and deletions so search visibility follows the source.
- **Interoperability** — Jarvis is one ingestion destination and accepts the same messages from other authorized producers. Its API documentation is generated and served automatically by FastAPIOffline.

[MCP transports](https://modelcontextprotocol.io/specification/latest/basic/transports) · [MCP authorization](https://modelcontextprotocol.io/specification/latest/basic/authorization)

## Proposed pilot and decisions

- **Week 1.** Confirm the managed desktop OS, call app, installer distribution, supported local plugin transport, and direct network path from the harness to the Client. Review which parts of upstream Murmur can be reused for the approved recording scenario.
- **Week 2, subject to approval.** Use one desktop, one read-only local MCP plugin, and one scraper. Start with synthetic or explicitly approved records. Include call capture only after approving the capture scope and endpoint. Proposed checks cover delivery to the correct private channel, successful pairing, expired and replayed codes, device revocation, isolation between MCP and collector permissions, offline behavior and resuming an interrupted upload.
- **Priorities.** Support the personal-task pilot first, then local call recording and MCP, meeting coordination, and command mode or voice. Tetris kickoff and approval decisions were recorded Done. Installation, work-data access, recording, and verification remain separate owner decisions.

Requirements evidence supplied in the planning thread includes owner note `3AB0FB02A5706E1F0FAC`, Eden’s pilot note `ACC7176E8DAFD7C59E614283C766FDEB`, Albert request `3A64EADAF6C10505ABCA`, and the subsequent owner corrections.
