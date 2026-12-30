# Alfred desktop client

## Install and connect

Download Alfred from your organization's assistant site. Start it in your own desktop session.

| Platform | Installation | Credential store |
| --- | --- | --- |
| Windows | Run `Alfred-Setup.exe`. It installs under `%LOCALAPPDATA%\Alfred`. Open Alfred from Start. | Windows Credential Manager |
| macOS | Open `Alfred.dmg`, drag Alfred into Applications and launch the installed copy. | Login Keychain |
| Linux | Run `chmod +x alfred-linux` and then `./alfred-linux`. It installs and starts `~/.local/bin/alfred`. | An unlocked Secret Service provider on the desktop D-Bus session |

Open [Alfred on this device](http://127.0.0.1:8765/) if the browser does not open automatically.
Enter the HTTPS origin of your trusted site in **Site address**, enter a recognizable
device name and choose **Connect**. HTTP is supported only for loopback development. Check the signed-in account and
device name in **My Connections** and confirm within ten minutes. The local page checks
pending registrations while open. **Check status** refreshes a device on demand.
For manual pairing, generate a code under **My Connections** on your site and enter it
in Alfred's **Pairing code** field before connecting. Only the latest code for
your account works. It expires after ten minutes and can be used once.
Hyphens, spaces and letter case are optional. Leave the field blank for browser
confirmation. Alfred clears the code on submission. If the result is uncertain,
use **Check status** before generating another code. Alfred can recover a
successful registration after a restart without sending the code again.

Device credentials last 90 days. Alfred checks renewal deadlines at startup
and every five minutes while running, even with the settings page closed.
Renewal starts after 60 days. Existing undated credentials are due immediately.
The expiry appears beside the connection. During rotation Alfred pauses uploads
and reconnects tool access after confirmation. The device ID, schedules, local
routes and queues stay with the pairing. If renewal is unconfirmed, unlock the
OS vault, check connectivity and use **Check status** to retry.

After expiry or revocation, **Pair again** fills the address and device name
for a separate connection. Choose its schedules and tool access explicitly.
Old pending uploads remain scoped to the original pairing.
Revoke the device under **My Connections** on your site before using **Forget** to remove its local entry and vault key.
If confirmation expires, forget the pending device and start again.

The credential stays in the OS vault. The one-time browser state is separate. Avoid
logging browser URLs or query strings during pairing. Keep the vault accessible to
your session. There is no plaintext fallback. Use a single-user workstation since
other local processes with access to the loopback port can also reach the controls.

## Settings and local monitoring

Save changes on the control page. **Run when I sign in** starts Alfred without opening
the browser at the next login using the Windows user Run key, a macOS LaunchAgent
or Linux XDG autostart. Closing the tab leaves Alfred running. Disable startup before
uninstalling. Quit the process through the OS before replacing the executable or
editing the JSON directly. Restart after changing the port.

Alfred creates `config.json` beside the executable, including inside
`Alfred.app/Contents/MacOS/` on macOS, or next to `src/main.py` in development.
The containing directory needs to be writable by this user. Use a user-owned
Applications directory when the system copy is read-only. Do not launch from the DMG.
The file holds preferences and connection references. Treat it as private and do
not put passwords or tokens in it. Replacing a macOS bundle can remove its settings,
and modifying the bundle can affect signature verification. The supplied builds
do not include publisher signing or notarization.

At startup Alfred creates and checks the configured data directory (default
`~/.alfred`) for write access. Add absolute file or directory paths, one per line.
The watcher compares names, modification times and sizes in memory every five
seconds and reports changes and inaccessible paths. It includes nested files,
skips traversal through symbolic links and drops removed watches. Brief changes
between scans can be missed. Watching does not read file bodies, create conversations,
schedule collectors or transfer data. The standalone Outlook script below remains separate.

## Activity and integrations

Open **Alfred** from the Windows tray, macOS menu bar or Linux StatusNotifier
menu. Use the local page directly on desktops without a supported icon host.
**Quit Alfred** stops the service. On Linux the session needs a StatusNotifier
watcher at startup. Start Alfred again if the shell wasn't ready.

The integration registry is intentionally empty. The desktop host does not
start Jabber recording, transcription, Outlook mail or Calendar. There are no
simulated providers or sample uploads. The standalone Outlook command below
remains independent. Pairing and local MCP tools work independently of collectors.

When an integration is registered, its submenu shows the current status and
available actions. The web page also lets you choose a confirmed destination,
set the pull interval (10–86,400 seconds), enable automatic collection and
**Save schedule**. Disabling the schedule stops new pulls and uploads. Work
already started can finish. Integration actions remain independent of scheduling.

**Activity** counts items by their latest status change across local component
queues. Select the last hour, day, week or calendar month (UTC, clamped to
the last day of the prior month). Pending includes in-flight requests.
Integration rows include older pending and unresolved items. **Retry failed
and unconfirmed uploads** requeues eligible items for the enabled destination
only. Files require a stored original path and revision. Transcripts require
a valid stored Alfred ID. Interrupted sends and ambiguous responses remain
**Unconfirmed** until resolved. Alfred never automatically replays them.

Each component has its own SQLite file under
`<data folder>/components/<key>/queue.sqlite`. Restrict access to this local
folder. Pending content and checkpoints are local data in plaintext. Successful
uploads release their queued body and retain the source key and returned ID.
File staging also retains the exact path, latest revision and content digest
per pairing and source so duplicate detection survives a restart.
Use a private disk with encryption enabled. Restart to change the data folder.
Changing folders does not move queues. Forgetting a connection stops its
schedules and relay. Pending records stay scoped to that original pairing
and cannot be reassigned by choosing another account.

## Local MCP routes

Alfred binds only to IPv4 loopback. The local controls check the socket
addresses, Host and browser origin. There is no public or loopback HTTP
`/mcp/{prefix}` forwarding endpoint. Do not reverse proxy the control page.

In **Settings**, select one confirmed pairing under **Tool access**, enter
one prefix and destination per line, and save. Tool access defaults to Off.
Only grant access to tools you trust the selected account to use.

- `notes = 9000/mcp` reaches `http://127.0.0.1:9000/mcp`.
- `notes = /notes/mcp` reaches an ASGI app mounted at `/notes` on
  `alfred.mcp.mounted`, with its own internal `/mcp` handler. Provide the
  application's lifecycle when registering a stateful mount.
- Use at most 128 distinct prefixes of up to 64 letters, digits, underscores,
  dots and hyphens. Do not start with a dot. Use plain paths without query
  parameters, traversal, secrets or the Alfred control port.

Each prefix has an optional **Bearer token** password field. Select a paired
account and enter the token without the Bearer scheme. Save to set or replace
it. The page shows only whether a token is configured. Leave the field blank
to keep it, or check **Remove saved token** to use the route without one.
Changing the destination or account requires replacing or removing the token.
Switching Tool access off requires removing saved tokens. Deleting a route or
forgetting its selected pairing retires its credentials.

Alfred stores tokens in the native OS vault. Opaque references bind each entry
to a pairing, prefix and exact local destination. Alfred stages replacements
before switching settings and retries interrupted vault cleanup at launch or
on the next save. Unlock the vault and save again if cleanup remains pending.
Configured means a reference exists. If the entry is missing or locked, the
tool call fails. Replace a missing token to restore access.

Alfred initiates the [authenticated WebSocket](../connector/alfred/README.md#wire-protocol)
to the chosen site origin. Changing the pairing, routes or tokens replaces the
session and registers the complete prefix list, including an empty list.
After a disconnect the client reconnects with backoff and registers again.
The connector discovers prefixes through the single Jarvis MCP server.
Local destinations and the device credential stay out of tool arguments.

The local proxy initializes a Streamable HTTP session for each tools/list
or tools/call, handles JSON or event-stream responses, and disposes of the
session when supported. A call has a 20-second local deadline and a 1 MiB
response limit. Heartbeats continue while the tool runs. Disconnected and
timed-out operations are never replayed. Alfred resolves a configured token
for each invocation and sends it as an Authorization bearer header to the
selected local target throughout that session. Redirects are disabled. Alfred
rejects results containing the literal token. Only use trusted local tools
that keep credentials private.

## Trusted desktop workflows

The desktop runs five built-in workflows in process. Each policy below is
packaged beside its Python implementation under `src/alfred/skills/`.
The host imports the scripts directly. Settings and remote requests cannot
supply scripts or change policy.

| Workflow | Responsibility |
| --- | --- |
| [Monitor](src/alfred/skills/monitor/SKILL.md) | Compare local metadata snapshots and report changes to the control page. |
| [Collection](src/alfred/skills/collection/SKILL.md) | Lock each collector queue, recover interrupted sends and commit checkpoints with staged items. |
| [Upload](src/alfred/skills/upload/SKILL.md) | Claim ordered batches and record confirmed IDs, known failures and uncertain writes. |
| [Pairing](src/alfred/skills/pairing/SKILL.md) | Validate the origin, pair by browser or code, renew credentials and enforce the device binding. |
| [Relay](src/alfred/skills/relay/SKILL.md) | Authorize each registered prefix and dispatch one local tool request at a time. |

The loopback service protects local controls and supplies pairing with native
vault operations. Core owns the watcher, collector timers, locks and relay
lifecycle. It looks up the selected pairing's credential for each pending batch
and each WebSocket connection attempt. The filesystem, site HTTP, WebSocket
and MCP adapters handle local operations and wire protocols. They have no
queue or vault access. Keep the release allowlist in `build-release.sh` and
the policy data paths in `packaging/build.py` current when adding workflows.

## Extension API

Register trusted collector workflows in `src/main.py` by passing them in
`create(settings, integrations=(...), desktop=desktop)`. Include their modules
in the explicit release allowlist. The contract lives in
[core.py](src/alfred/core.py) and [collector.py](src/alfred/skills/collection/scripts/collector.py).

- Implement `Integration.key` as a stable unique lowercase identifier starting
  with a letter, using letters, digits, underscores or hyphens (64 characters max).
- Return a quick immutable `Menu(name, status, actions)` from `menu()`. Each
  `Action(key, label, enabled=True)` uses a unique URL-safe key. Both the web
  page and native menus use this snapshot. Include recording state and relevant
  details in the status when applicable. Keep sensitive content out of tooltips.
- Implement `async action(key)` and `async pull(queue: Pull)`. Alfred serializes
  these methods per component and rechecks action availability on invocation.
  Keep blocking provider work off the event loop. Release resources in
  `async close()`.
- Read `queue.checkpoint()` (initially None). Call
  `queue.stage(next_checkpoint, items)` for each bounded page. Each item is
  `(stable_source_revision, metadata_dict, json_data, is_completed_transcript)`.
  Use a distinct source key for each revision. The checkpoint and new queue
  rows commit together. Duplicate transcript source keys within a pairing are ignored.
  Keep provider-specific recovery state in the component. Do not start an
  independent uploader or wait for a callback.
- Supply `metadata.original_path` exactly as recorded, including case and
  separators. Use an absolute POSIX, Windows drive or UNC path without NULs.
  Omit it only when the source key itself is the original absolute path.
  Alfred treats this as an opaque identifier and reserves `metadata.file_revision`.
  Reusing a source and path with changed metadata or data stages a new revision.
  Unchanged restaging is ignored. Each queue allocates increasing revisions
  using nanosecond time and its persisted maximum. Retries reuse the saved revision.
- Core drains files in batches of up to 32 to `/api/alfred/ingest`.
  The server returns IDs in input order. Within an organization, owner and paired
  device, the same exact path shares one ID across revisions. A newer revision
  replaces contents and metadata. Older writes cannot overwrite it. An identical
  retry succeeds and conflicting data at the same revision is rejected.
  Each completed transcript goes
  alone in a one-item array to `/api/alfred/transcript`. Only metadata and data
  leave the queue. Alfred reserves `metadata.transcript_id` and sets it to
  `'alfred-' + uuid4().hex` when first staging a transcript. Duplicate staging
  keeps the original entry. Explicit retries reuse the same metadata and data
  so the server can deduplicate the upload and private message. Alfred requires
  the same ID in `ids[0]` before releasing the body. There is no follow-up chat call.

## Development and releases

For source use, install [requirements.txt](requirements.txt) in a Python 3.12 virtual
environment and launch `python src/main.py` from `alfred/`. Pass `--background` to
skip opening the page. Keep this environment available if enabling login startup.

From the repository root on macOS, run
`bash alfred/build-release.sh VERSION OUTPUT_DIR` with an empty output directory.
The script writes **Alfred.dmg**, **alfred-linux** and, when configured,
**Alfred-Setup.exe** directly in that directory. No archive wrapper or version
subdirectory is created. [CI](../ci/README.md#alfred-desktop-packages) supplies
the chart version, renames the packages and maintains the stable download links.
See [installer publication](../docs/onboarding.md#publish-alfred-installers).

- **Mac** requires Python 3.12 with venv and pip (`ALFRED_MAC_PYTHON` defaults to
  `python3`), hdiutil and the native architecture intended for distribution.
- **Linux** uses Docker Desktop with `python:3.12-bookworm` and `linux/amd64`
  by default. Set `ALFRED_LINUX_PLATFORM` for a different Docker target or set
  `ALFRED_LINUX_BUILDER` to an SSH host with Python 3.12 as `python3`, venv,
  pip and binutils. Target a compatible glibc version and CPU.
- **Windows** requires `ALFRED_WINDOWS_BUILDER` pointing to a Windows SSH host
  with `py -3.12` and Inno Setup 6's `ISCC.exe` on PATH. An empty or unset host
  on macOS skips only Windows with a notice. A configured builder failure stops
  the release.

Use trusted SSH aliases with noninteractive authentication, known host keys,
SFTP and a common initial home directory for SSH commands and SFTP. Each builder
needs package index access for the disposable virtual environment and PyInstaller.
The coordinator copies only allowlisted source and packaging files. It excludes
local settings, vault data and previous artifacts. Remote builds use a unique
home-relative directory that the coordinator removes after retrieval.

## Outlook Inbox

Choose Outlook in **My Connections** to import mail from classic Outlook on Windows.
The first run uploads existing Inbox mail. Later runs upload newly discovered messages.
The collector reads Outlook locally through COM, leaves messages and read flags unchanged,
and uses no Microsoft Graph connection or Outlook password.

1. Open classic Outlook under your Windows account. Your site sign-in email must
   match the only Outlook account delivering to the default store. Shared folders,
   other stores, subfolders and the new Outlook app are outside this collector’s scope.
2. Under **My Connections** on your site, generate a separate Outlook upload token for that account.
3. From this directory in Windows PowerShell 5.1, replace the example origin and email
   and run the command below. Check the displayed destination before pasting the token
   at the masked prompt. Keep tokens out of commands, chat and configuration files.

```powershell
.\outlook.ps1 -EnableOutlook -JarvisUrl https://workspace.example.org -Mailbox user@example.org
```

Add `-Watch` to repeat every five minutes while Outlook and the console stay open.
Use `-IntervalSeconds 60` to change the interval. Press Ctrl+C to stop. Revoke the
Outlook token in My Connections to block further uploads. After a failure or token
rotation, restart the command and enter the current token. No service is installed.

Alfred sends ordinary mail (`IPM.Note`) as subject and plain text body, limited to
500,000 UTF-16 units combined, plus sender, received time, folder and mailbox.
Attachments are excluded. Each HTTPS POST to `/api/v1/alfred/outlook/records` carries
`record_id`, `content` and `provenance` with the Outlook bearer token. Redirects are
disabled. The server is responsible for matching the token owner to the supplied mailbox.

Each pass scans Inbox metadata and skips acknowledged IDs, including after a restart.
Only hashes of acknowledged IDs are kept in `%LOCALAPPDATA%\Jarvis\Alfred\Outlook`,
separately per site origin and mailbox. An interrupted upload can be submitted
again with the same ID. Only `accepted` and `duplicate` advance progress. Editing or
deleting mail in Outlook does not update or remove prior imports.

See the [Alfred connector](../connector/alfred/) and [remaining desktop work](../MURMUR-CLIENT-PLAN.md).
