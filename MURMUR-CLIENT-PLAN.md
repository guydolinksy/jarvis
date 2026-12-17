# Murmur Client plan

Planning baseline · 17 December 2026

Murmur Client is a desktop fork of `bashycodes/murmur` for local recording and transcription, proxy access to pluggable local MCP servers, and pluggable local scrapers. It exposes standard MCP to compatible harnesses and can submit scrape results to any ingestion service implementing the contract below.

The upstream project documents a Rust dictation core, Windows Tauri and Android apps, and on-device speech recognition. Windows is the provisional first desktop platform. Two-sided call capture and a macOS desktop shell remain unverified. Confirm the first managed OS and target call app before estimating recording work. Source retrieved 14 December 2026. [Murmur repository](https://github.com/bashycodes/murmur)

## Client responsibilities

| Component | Scope |
|---|---|
| Recording | Reuse upstream speech capture and transcription where suitable. Add explicit start and stop actions and visible recording status for the approved call scenario. Keep raw audio local by default. Approve transcript transfer separately. |
| MCP proxy | Expose standard remote MCP endpoints reachable from the agent runtime. Authenticate incoming requests, authorize access to local capabilities, route to the selected plugin, and handle the plugin’s own authentication. |
| Local scrapers | Run approved collectors against endpoint-accessible apps, exports, or files. Each scraper declares its configuration, source scope, permissions, and checkpoint behavior. Persist checkpoint and pending upload state locally. |
| Onboarding | Distribute the signed installer link through Jabber. Configure the local plugins in Murmur and enter the MCP URL and authentication header in the user’s harness. Keep Client credentials in OS-protected storage. |

## Planned APIs and plugin contracts

The transport and ingestion field names below are proposals. Each interface can be used independently.

### Agent harness → Murmur MCP proxy

- The harness stores each user’s MCP **base URL and authentication header**. The agent connects directly to that URL using standard MCP. Streamable HTTP over HTTPS is the proposed pilot transport.
- Murmur validates the header before exposing tool discovery or forwarding a tool call. It applies the local capability policy and invokes the selected plugin with that plugin’s own credentials. The agent treats the URL as an ordinary MCP server.
- An approved network path from the runtime to the Client is a deployment dependency. If the Client is offline or the plugin fails, surface an availability or tool error. An expired request requires a fresh call.

### Murmur proxy → local MCP plugin

Use standard MCP over the plugin’s supported transport, such as local `stdio` or loopback HTTP. A plugin declares its identity, version, supported transport, required permissions, and capabilities. Murmur controls which plugins can run and which capabilities each endpoint exposes.

### Local scraper → ingestion API

- **Proposed route** — `POST /api/v1/ingest` over HTTPS. Use a scoped producer credential in the authentication header. This credential is separate from credentials for serving MCP or accessing a local source.
- **Request** — A JSON message containing `source_id`, `record_id`, `source_version`, `operation` (`upsert` or `delete`), and `provenance`. Upserts include `access` and either `content` or an approved `artifact_ref`. Hold content whose permissions cannot be established.
- **Response and retries** — Advance the local checkpoint after acceptance or duplicate acknowledgment. Retry temporary failures with the same source, record, and version identity. Surface permanent validation or authorization failures. Use stable versions and send permission changes and deletions so search visibility follows the source.
- **Interoperability** — Jarvis is one ingestion destination and accepts the same messages from other authorized producers. Its API documentation is generated and served automatically by FastAPIOffline.

[MCP transports](https://modelcontextprotocol.io/specification/latest/basic/transports) · [MCP authorization](https://modelcontextprotocol.io/specification/latest/basic/authorization)

## Proposed pilot and decisions

- **Week 1.** Confirm the managed desktop OS, call app, installer distribution, supported local plugin transport, and direct network path from the harness to the Client. Review which parts of upstream Murmur can be reused for the approved recording scenario.
- **Week 2, subject to approval.** Use one desktop, one read-only local MCP plugin, and one scraper. Start with synthetic or explicitly approved records. Include call capture only after approving the capture scope and endpoint. Proposed owner-selected checks cover incoming and downstream authentication, offline behavior, and resuming an interrupted upload.
- **Priorities.** Support the personal-task pilot first, then local call recording and MCP, meeting coordination, and command mode or voice. Tetris kickoff and approval decisions were recorded Done. Installation, work-data access, recording, and verification remain separate owner decisions.

Requirements evidence supplied in the planning thread includes owner note `3AB0FB02A5706E1F0FAC`, Eden’s pilot note `ACC7176E8DAFD7C59E614283C766FDEB`, Albert request `3A64EADAF6C10505ABCA`, and the subsequent owner corrections.
