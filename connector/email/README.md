# Email connector

Users connect their verified email address with an app password to import their INBOX. Jarvis reads messages without marking them seen. Onboarding mail comes from the configured service mailbox. It includes the welcome and each selected skill in order, with clickable links in HTML and a plain-text alternative.

## Trusted workflows

The existing `python -Bu worker.py` entrypoint starts independent personal import, service inbox and outbound pollers and the threaded send listener. It loads TLS trust at startup, binds reports to leases and calls the following local scripts directly. Each SKILL.md describes the policy its script implements. Mail content cannot select a script.

| Policy | Script | Responsibility |
| --- | --- | --- |
| [Inbox sync](skills/inbox_sync/SKILL.md) | [sync.py](skills/inbox_sync/scripts/sync.py) | Scope, UIDVALIDITY, scan budgets, stable IDs and acknowledged pages |
| [Service inbox](skills/service_inbox/SKILL.md) | [receive.py](skills/service_inbox/scripts/receive.py) | Verify direct mail, preserve thread headers and acknowledge progress |
| [Service delivery](skills/service_delivery/SKILL.md) | [deliver.py](skills/service_delivery/scripts/deliver.py) | One service message, ordered skills, confirmation links and threaded replies |
| [Explicit send](skills/personal_send/SKILL.md) | [submit.py](skills/personal_send/scripts/submit.py) | Grant checks, [freshness](skills/personal_send/scripts/freshness.py) and single submission |

`jarvis_common.sessions.claim_credentials` resolves worker grants at claim time. Outbound mail also uses a job grant, even though the sending mailbox belongs to the service. The shared send listener resolves each send grant separately. No grant is cached or copied into a worker job. The local IMAP and SMTP adapters receive only the connection and message inputs needed for each operation. They have no backend, MongoDB or credential store access.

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

## Personal inbox progress

Administrators set the IMAP sync interval for each email configuration in Connectors. Creation, full replacement (`PUT`) and stored configurations require the top-level `sync_interval_seconds` field, an integer from 1 to 86,400. A `PATCH` may omit it only when the stored interval is valid. A missing or invalid required interval raises a configuration error. There is no fallback schedule.

After a successful sync, the backend schedules the next sync for that personal inbox using the configured interval. Email jobs need no interval field. An idle worker checks for jobs every five seconds, so a due sync may start later. Changing the interval preserves inbox progress and leaves retries, job polling and outbound delivery unchanged.

The worker claims jobs under `/api/v1/workers/email` and opens INBOX read-only. The initial scan starts at the oldest available UID. Subsequent scans resume after the last accepted UID, up to the UIDNEXT snapshot taken at selection. A different configuration ID, IMAP host, port, mailbox or UIDVALIDITY starts a new scan with independent record IDs. The backend commits each page and checkpoint together. This imports new messages and does not reconcile later moves or deletions.

Each claim scans up to 32 ranges of 8,192 UIDs, fetches at most 100 messages and stops starting new reads after 150 seconds. Each BODY.PEEK fetch reads at most 512 KiB. The worker prefers plain text, falls back to text extracted from HTML and does not download remote resources or index attachments. Content includes the subject and up to 100,000 characters total. Long messages may be incomplete. Messages with more than 128 MIME parts, unparseable messages and empty records are skipped. Headers are untrusted provenance and confer no permissions.

## Explicit sending

Private `POST /send` on port 8091 accepts exactly six strings. Supply `user_id`, exact `config_id`, `channel` (one ASCII recipient), `text` (up to 4,000 characters), `at` (ISO 8601 with offset) and `as` (`me` or `assistant`). Never include credentials or connection settings.

The common listener resolves a fresh grant through `POST /api/v1/workers/email/personal` with all fields except text. It verifies the binding and expiry. Personal sending requires Allow send on the selected connection. Assistant sending uses the authorized Jarvis mailbox. The grant supplies the username, IMAP and SMTP hosts and ports, IMAP password and SMTP password. From and the envelope sender match the login.

After SMTP accepts the recipient and before DATA, the worker checks the account's read-only INBOX and unique IMAP `\Sent` special-use folder. The provider needs to retain complete incoming and outgoing history there, including SMTP submissions. The worker searches by delivery day with a time-zone margin, reads INTERNALDATE in batches of 100 and checks exact addresses across subjects and threads. It rechecks both mailbox snapshots. The check has a 15-second budget. IMAP cannot detect provider-side omissions or make this check atomic with SMTP submission.

HTTP 200 returns the accepted Message-ID in `message_id`. A newer peer exchange returns 409 `stale`. A shared delivery second, ambiguous folder, changed snapshot, missing history support, incomplete read or IMAP failure returns 424 `freshness_unavailable`. Other errors include `forbidden` (403), `invalid` (422), `unsupported` (501), `unavailable` (503) and `uncertain` (502). Never replay an uncertain submission.

## Service inbox

Administrators set `poll_interval_seconds` separately from personal sync and configure `trusted_authserv_id` as the receiving server's hostname. Use only a receiving boundary that strips forged local Authentication-Results fields, prepends its own results and enforces mailbox identity within the authenticated domain. DMARC authenticates a domain alone. The worker requires the top result to match this server and contain an unambiguous DMARC pass with the exact From domain. It skips ambiguous recipients, automated or list mail, bounces, self mail and invalid thread headers. It accepts direct mail addressed to the exact service mailbox without Cc or Bcc. Only use this account for direct delivery.

A separate poller posts `{}` to `/api/v1/workers/email/inbox/claim`. A 204 means no job. For a 200 lease it reads the service INBOX without changing flags. On first use or UIDVALIDITY change it acknowledges UIDNEXT minus one and skips existing mail. Otherwise it examines up to 20 messages in one 8,192-UID range. It skips messages reaching the 512 KiB fetch cap and sends up to 50,000 body characters per accepted message, preserving quotations as data. Only the outer headers determine identity and threading.

Each successful claim posts one page to `/api/v1/workers/email/inbox/{job_id}/page` with the lease, UIDVALIDITY and last UID checkpoint, and messages, even for an empty page. BE acknowledges with 204 and owns all progress, deduplication and reply routing. Failed claims expire. This poller does not import service mail into personal search.

## Service mailbox delivery

A separate poller claims outbound jobs under `/api/v1/workers/email/outbound`. The SMTP login address is also the sender. Each job targets one mailbox. BE supplies the required RFC Message-ID and may supply a subject, In-Reply-To and an ordered References list. The worker validates headers before submission and marks threaded replies with `Auto-Submitted: auto-replied` to deter response loops. Use ASCII mailbox addresses and printable ASCII app passwords. Supply Markdown links with absolute HTTP or HTTPS URLs and percent-encode parentheses in URLs. The renderer escapes raw HTML.

Private contact jobs use the same delivery path with no offered skills. For onboarding, BE supplies `skill_urls` in the same order as `skills`. HTML mail links each skill name to its Jarvis confirmation page. Opening or previewing a link does nothing by itself. The intended recipient signs in and confirms once within 24 hours to submit `Onboard skill <name>` as a normal LibreChat turn. Verified incoming mail and confirmed actions can receive a threaded answer through the same service account. Plain text omits generated action URLs. Both formats preserve authored links in the welcome and skill messages.

If the URL list is missing or its length differs from the skill count, all names retain their original formatting without generated links. An invalid URL in a correctly sized list affects only its own skill.

Success means the SMTP server accepted the message. The worker reports the lease and success flag once. A disconnect during submission can leave delivery uncertain even when the worker reports failure. The backend must retire claimed outbound jobs without automatically reissuing them, including after worker loss or a missing result. Check delivery independently before requesting another invitation.
