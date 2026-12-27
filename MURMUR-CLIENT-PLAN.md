# Alfred desktop client plan

## Alfred requirements

Implementation order and remaining decisions. The [desktop setup](alfred/README.md) and [registration API](connector/alfred/README.md) describe current behavior. API and tool names below are proposed unless identified as existing.

### What the user sees

1. A completed call produces a private LibreChat conversation. Its opening message says **transcript uploaded** and identifies the call. The reply summarizes decisions, lists sourced action items and distinguishes saved tasks from suggestions. No audio leaves the computer by default.
2. Selecting Task Management or asking in chat sets up one workday Morning Brief. Show the next run only after confirmation. The scheduled agent calls [contact_user](JARVIS-SERVER-PLAN.md#private-contact-as-jarvis) as Jarvis for each private message. Use the verified owner’s current primary unless the owner chose a private connector or channel. Send one short message per open task between counted 🌅 START and 🏁 FINISH messages.
3. Users enable collectors and local MCP tools in Alfred, see recording status and inspect upload activity. LibreChat accesses those tools through Alfred’s local proxy only.

### Desktop workflow boundary

Adding a path starts local monitoring. Snapshots stay in memory and include only file metadata. Monitoring does not upload files. Alfred Core schedules the [trusted workflows](docs/connector-workflows.md) and supplies the paired credential from the operating system's store when opening a Jarvis session. Separately, each registered collector keeps pending items and recovery state in its own queue. A disconnected device retains that queue.

The desktop initiates reverse MCP. On the server, authenticate the device and bind the owner before dispatching an upload or accepting a relay. Only a completed transcript takes the private inbound path. The installed LibreChat skill decides how to review it.

## Jarvis changes required

### 1. Review new records and update tasks before delivery

Use Jarvis MCP `search_conversations` without a keyword to page through Elasticsearch by storage time. The private RustFS originals and their search documents share one expiry instant. Access to both depends on current grants. Use [Jarvis - Storage](skills/jarvis-storage.json) for `morning-brief/state.json`. Load the existing task list and review everything stored for the owner since the last successful checkpoint. Reconcile changes, save the revised list and checkpoint together, then send the complete current open list, including unchanged tasks. Follow the [Morning Brief review and delivery rules](JARVIS-SERVER-PLAN.md#morning-brief). This runs in Jarvis without an Alfred desktop process.

### 2. Synchronize local MCP configuration

On save, advertise the new prefixes over the paired WebSocket. LibreChat discovers them through `alfred_routes` and uses `alfred_call` for the selected device and prefix. Keep local destinations and secrets on the device. Use the single Jarvis MCP server for discovery and invocation.

### 3. Finish pairing and calendar support

Issue private, short-lived single-use manual codes with expiry and instructions. Keep live secrets out of reusable skills, history, logs, analytics and model context. Add device credential renewal. Accept separately authorized Outlook calendar occurrences and return authorized single-occurrence changes with provider revision and confirmation state. See [calendar requirements](JARVIS-SERVER-PLAN.md#calendar).

## Alfred implementation order

### Desktop foundation

1. **Controls.** Configure each local collector. Provide explicit recording controls and live status in the web app. Show recording details in tooltips or the status menu, with web controls available on desktops without a tray. Show upload successes, failures and pending work for 1h, 1d, 1w and 1m (one month).
2. **Core.** Schedule pulls from local components. Use the [connector contract](connector/alfred/README.md). Send ordinary artifacts as arrays to `/api/alfred/ingest` and each completed transcript as a one-element array only to `/api/alfred/transcript`. Associate returned IDs with input positions. Keep collector checkpoints and pending data inside each component. No upload-result callback to components.
3. **Local MCP proxy.** Implement the desktop side of the [connector protocol](connector/alfred/README.md). Open `/api/alfred/ws` with the paired credential, register configured prefixes on connection and save, respond to heartbeats and re-register after reconnecting. Forward calls by prefix to a mounted or localhost MCP server and return the matching response over the socket. Keep local destinations and credentials on the device. Keep inbound network access closed.
4. **Desktop integration.** Offer Open Alfred and one submenu per registered integration on Windows, macOS and supported Linux trays. Show the integration name, live status and enabled actions. The web app exposes the same control surface when native menus are unavailable. Register each component through the [Integration protocol](alfred/src/alfred/core.py). Keep display code independent of provider logic.

| API | Behavior |
| --- | --- |
| `key` | Stable integration ID for settings, queue and menu dispatch |
| `menu()` | Return `Menu(name, status, actions)`. Render the name as a submenu with status first and one entry per `Action(key, label, enabled)`. |
| `await action(key)` | Run a currently enabled action selected from the menu or local web app. |
| `await pull(queue)` | Read the pairing-specific checkpoint. Stage items and the next checkpoint together. |
| `await close()` | Release local resources at shutdown. |

With no registered integrations, provide access to Alfred and its settings without showing fictitious collectors or recording activity.

### Source integrations on hold

5. **alfred-jabber.** Integrate Murmur’s local call detection, recording and transcription from the sibling checkout’s `apps/murmur-windows/src/meetings/{detect,record,transcript}.rs` and local ASR crates. Produce timestamped transcripts. Keep raw audio local by default. Persist checkpoints and pending work, and recover interrupted processing. Exclude Jabber export files and personal server sessions.
6. **alfred-outlook mail.** Adapt the [local Inbox collector](alfred/README.md#outlook-inbox) to the pull interface with its own durable checkpoints, pending items and recovery. Keep it independent of server IMAP.
7. **Calendar.** Refresh separately authorized calendars from one year back through one year ahead. Expand recurrences locally. Preserve individual occurrence and calendar IDs, recurrence flags, original timezone, revisions, ongoing meetings, moved exceptions, cancellations, private items and all Outlook properties. Include importance, sensitivity, organizer, attendee roles and responses, availability, categories, reminders, online meeting details and false or zero values. Apply authorized changes only to the selected occurrence. Reconcile conflicts and distinguish pending changes from provider confirmation. Keep mail and calendar sync independent.

### Later

8. **Credentials.** Add manual code entry and renewal through the OS vault. Decide whether to include manual instructions in the skill and support replacement codes or interrupted pairing recovery.
9. **Future work.** Voice and command mode.
