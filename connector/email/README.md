# Email connector

Users connect their verified email address with an app password to import their INBOX. Jarvis reads messages without marking them seen. Onboarding mail comes from the configured service mailbox. It includes the welcome and each selected skill in order, with clickable links in HTML and a plain-text alternative.

## Trusted workflows

The existing `python -Bu worker.py` entrypoint starts independent inbox and outbound pollers and the threaded personal listener. It loads TLS trust at startup, binds reports to leases and calls the following local scripts directly. Each SKILL.md describes the policy its script implements. Mail content cannot select a script.

| Policy | Script | Responsibility |
| --- | --- | --- |
| [Inbox sync](skills/inbox_sync/SKILL.md) | [sync.py](skills/inbox_sync/scripts/sync.py) | Scope, UIDVALIDITY, scan budgets, stable IDs and acknowledged pages |
| [Service delivery](skills/service_delivery/SKILL.md) | [deliver.py](skills/service_delivery/scripts/deliver.py) | One service message, ordered skills and confirmation links |
| [Personal send](skills/personal_send/SKILL.md) | [submit.py](skills/personal_send/scripts/submit.py) | Send permission, sender and recipient validation, submission outcome |

`jarvis_common.sessions.claim_credentials` resolves both worker grants at claim time. Outbound mail also uses a job grant, even though the sending mailbox belongs to the service. The shared personal listener resolves each send grant separately. No grant is cached or copied into a worker job. The local IMAP and SMTP adapters receive only the connection and message inputs needed for each operation. They have no backend, MongoDB or credential store access.

## Deployment

Use the repository root as the Docker build context and `connector/email/Dockerfile` as the build file. The worker installs `jarvis-common` on Python 3.13, runs as UID/GID 10001 and needs no persistent volume. Allow only the backend to reach TCP 8091 on the private network. Do not expose it through ingress.

| Environment | Value |
| --- | --- |
| `JARVIS_URL` | Private backend origin, for example `http://be:8000` in Compose |
| `MONGO_URL` | Private MongoDB connection URI with read access to `jarvis.connector_credentials` |
| `CREDENTIAL_KEY` | Email-only random secret of at least 32 ASCII characters matching the email entry in the backend's `CONNECTOR_CREDENTIAL_KEYS`. Used only to decrypt stored credentials. |
| `JARVIS_CA_FILE` | Optional mounted PEM bundle readable by UID 10001. Loaded alongside system trust at startup even for an HTTP backend. Restart after rotation. |

Enable `email` in the backend's `CONNECTORS_ENABLED`. Keep the worker API and send listener private. Neither authenticates callers. Restrict egress to the private backend on TCP 8000, MongoDB, DNS and intended mail servers. Configure mail hosts, ports and service credentials through Jarvis.

Inbox and service mailbox claims carry a lease, job settings and a `credential_id`. The worker retrieves the encrypted credentials from MongoDB and checks the 60-second expiry and exact job ID before connecting. Inbox jobs receive only the IMAP password. Outbound jobs receive only the service SMTP password. Each job uses its own site settings and credentials.

IMAP and SMTP require implicit TLS (typically 993 and 465) with verified hostnames. There is no STARTTLS or plaintext fallback. The worker checks every resolved destination and connects to a checked address. Private enterprise networks are supported. Loopback, link-local, metadata and other unsafe addresses are rejected.

## Inbox progress

The worker claims jobs under `/api/v1/workers/email` and opens INBOX read-only. The initial scan starts at the oldest available UID. Subsequent scans resume after the last accepted UID, up to the UIDNEXT snapshot taken at selection. A mailbox, account, configuration or UIDVALIDITY change starts a new scan with independent record IDs. The backend commits each page and checkpoint together and schedules the next successful sync after five minutes. This imports new messages and does not reconcile later moves or deletions.

Each claim scans up to 32 ranges of 8,192 UIDs, fetches at most 100 messages and stops starting new reads after 150 seconds. Each BODY.PEEK fetch reads at most 512 KiB. The worker prefers plain text, falls back to text extracted from HTML and does not download remote resources or index attachments. Content includes the subject and up to 100,000 characters total. Long messages may be incomplete. Messages with more than 128 MIME parts, unparseable messages and empty records are skipped. Headers are untrusted provenance and confer no permissions.

## Personal sending

Private `POST /send` accepts only four nonblank strings, `user_id`, `config_id`, `channel` (one ASCII recipient address) and `text` (up to 4,000 characters). Do not supply credentials or mail settings in the request.

The shared listener sends only the owner ID, configuration ID and channel to `POST /api/v1/workers/email/personal`. The backend checks the current owner, account binding and send permission for that configuration and returns only a credential ID. The listener reads the encrypted grant from MongoDB, checks its 60-second expiry and verifies all three fields and explicit send permission. Each request uses its own grant. Inbox access alone grants no sending rights.

The SMTP handler requires `allow_send` to be true. It uses the grant's `smtp_host`, integer `smtp_port`, `username` (the verified owner mailbox) and personal SMTP `password` for this submission only. It never substitutes IMAP or service mailbox credentials. Use printable ASCII app passwords. The connector authenticates once over verified implicit TLS, uses the login address for both From and the envelope sender, and requires SMTP acceptance of the exact recipient before submitting plain text.

HTTP 200 returns the submitted Message-ID in `message_id` after server acceptance. Errors use `error` with `forbidden` (403), `invalid` (422), `unsupported` (501), `unavailable` (503) or `uncertain` (502). Never replay an uncertain submission, including a lost response.

## Service mailbox delivery

A separate poller claims outbound jobs under `/api/v1/workers/email/outbound`. The SMTP login address is also the sender. Each job targets one mailbox. Use ASCII mailbox addresses and printable ASCII app passwords. Supply Markdown links with absolute HTTP or HTTPS URLs and percent-encode parentheses in URLs. The renderer escapes raw HTML.

Private contact jobs use the same delivery path with no offered skills. For onboarding, BE supplies `skill_urls` in the same order as `skills`. HTML mail links each skill name to its Jarvis confirmation page. Opening or previewing a link does nothing by itself. The intended recipient signs in and confirms once within 24 hours to submit `Onboard skill <name>` as a normal LibreChat turn. Email has no inbound chat reply. Plain text omits generated action URLs. Both formats preserve authored links in the welcome and skill messages.

If the URL list is missing or its length differs from the skill count, all names retain their original formatting without generated links. An invalid URL in a correctly sized list affects only its own skill.

Success means the SMTP server accepted the message. The worker reports the lease and success flag once. A disconnect during submission can leave delivery uncertain even when the worker reports failure. The backend must retire claimed outbound jobs without automatically reissuing them, including after worker loss or a missing result. Check delivery independently before requesting another invitation.
