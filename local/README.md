# Local Docker Desktop

Run `./local/start.sh` from the project root on macOS with Docker Desktop running.
The script uses Bash, Python 3 and OpenSSL. Select **Jarvis Docker** in PyCharm
for the same launch. The release script publishes artifacts and is unrelated.

## Local code execution

On Mac, LibreChat offers Run Code and programmatic MCP tools by default.
Use Docker Desktop with Linux containers. Install Node.js 18 or newer on
the host for first-launch Ed25519 key generation. From the project root,
prepare the packages on a connected Mac, then launch normally.

```sh
./local/start.sh --prepare-code
./local/start.sh
```

Preparation fetches [Code Interpreter v1.29.6](https://github.com/LibreChat-AI/code-interpreter/tree/v1.29.6)
into ignored `local/.state/code-v1.29.6`. Docker Compose builds the package
installer and runs it separately to populate the external volume
`jarvis-code-packages` (override with `CODE_PACKAGES_VOLUME`). Allow time
for Python compilation and downloads. Wait for successful completion before
starting. Use a separate volume when preparing replacements for a running
installation. Keep the directory with the upstream source and seccomp profile.

Every normal Mac launch uses `compose.code-mac.yaml` to build the six
native interpreter services through Docker Compose with layer caching.
The [Mac runner](https://github.com/LibreChat-AI/code-interpreter/blob/v1.29.6/docker-compose.mac.yml)
uses the upstream `sandbox-build` stage with NsJail, a dedicated seccomp
profile and a read-only `/pkgs` mount. It shares Docker Desktop’s Linux
kernel and requires additional Linux capabilities. Ordinary launches do
not run the package installer. The runner has no published port.

Use a full launch without service names to change `JARVIS_CODE_EXECUTION_MODE`.

- `disabled` omits the interpreter and both capabilities. It removes old
  interpreter containers and networks while retaining data, volumes and
  keys. Ordinary Jarvis MCP calls remain available. This is the default
  outside macOS.
- `nsjail` is the Mac default. For the published AMD64 direct runner, set
  `CODE_NSJAIL_SECCOMP` to the absolute path of upstream
  `seccomp/nsjail.json`. Supply the prepared volume with Python, Node,
  Bun and Bash at its root. The published launcher maps the read-only
  `/host-packages` mount to `/pkgs` inside its sandbox.
- `microvm` needs Linux AMD64 with accessible `/dev/kvm` and uses the
  baked runner. Docker Desktop on this Apple Silicon Mac uses NsJail.

For offline use, supply matching images and the prepared NsJail volume
before launch. Override full image references with `CODE_API_IMAGE`,
`CODE_WORKER_IMAGE`, `CODE_FILES_IMAGE`, `CODE_TOOLS_IMAGE`,
`CODE_EGRESS_IMAGE`, `CODE_REDIS_IMAGE`, and `CODE_NSJAIL_IMAGE` or
`CODE_MICROVM_IMAGE`. Setting `CODE_NSJAIL_IMAGE` bypasses the native Mac
build overlay. The published image defaults target AMD64 and pin the
[last image build before v1.29.6](https://github.com/LibreChat-AI/code-interpreter/compare/32d24b9eb23ce9ed8d172c801709b42295d10cf8...v1.29.6).
The release changed deployment files only. Use matching architecture,
packages, permissions and symlinks. No Jarvis runtime archive is needed.

Protect `local/.state/code.keys` like the existing local key file. Enabled
launches generate it once with owner-only permissions. LibreChat signs
per-user JWTs for the private API. The worker signs execution manifests
with a different key. The file server uses a dedicated RustFS account
restricted to the private `code-files` bucket. Separate random credentials
protect Redis, internal service calls and egress grants. Preserve this file
across restarts and keep rendered Compose configuration private.

## Source record retention

Newly stored source records expire after 90 days by default. To change the
period, set `JARVIS_RECORD_RETENTION_DAYS` to a positive integer when launching,
for example `JARVIS_RECORD_RETENTION_DAYS=30 ./local/start.sh`. Compose passes
the same value to the BE API, indexer, scraper and onboarding worker.

Retention starts when Jarvis stores an import, regardless of its source date.
BE keeps the original under the internal `imports-v2/` prefix in the private
RustFS bucket. The Elasticsearch index `jarvis-imports-v2` holds the
searchable content, source identity, owner grants,
object key, storage time and the same expiry instant. The BE indexer reconciles
the two stores and removes expired originals and index entries together.
MongoDB keeps operational state such as grants and collector checkpoints.
This configuration leaves legacy data untouched.

Changing the period affects new imports only. Personal files, Morning Brief
tasks and checkpoints use a separate durable workspace in the same bucket.
Compose sets no bucket lifecycle expiry.

## Private storage

Jarvis MCP lets each user work with private files. BE enforces the owner’s
path boundary. LibreChat and MCP have no storage credentials or direct
route to RustFS.

The launcher generates separate random passwords for RustFS and the BE
account in `local/.state/keys` (`LOCAL_RUSTFS_ROOT_SECRET` and
`LOCAL_RUSTFS_BE_SECRET`). Keep that file private and retain it alongside
the `jarvis_rustfs` named volume. The volume holds both objects and IAM
state. RustFS has no published ports and the console is disabled.

`rustfs-init` creates or reuses the private bucket, removes anonymous access
and configures the dedicated account. It exits successfully
when provisioning is complete. Only RustFS and its initializer receive the
root password. The BE API, indexer and scraper share the application settings
below and wait for successful provisioning. Onboarding has no RustFS credentials
or route to the private storage network.

All three writers retain the default Compose network for Elasticsearch
(`http://elastic:9200`) and outbound access. The bundled Elasticsearch and
RustFS endpoints use internal HTTP and require no additional CA certificate.
The BE image retains its normal trust store for outbound HTTPS.

The single local Elasticsearch node shares disk space with other applications.
Compose caps the free space required by the low, high and flood-stage disk
watermarks at 30, 25 and 20 GiB respectively. The default percentage thresholds
still apply when they require less space. If new imports cannot be searched
and Elasticsearch logs a high watermark warning, check the disk backing its
data mount. A single node has nowhere else to allocate shards.

| Environment variable | Local value |
| --- | --- |
| `JARVIS_S3_ENDPOINT` | `http://rustfs:9000` on the internal storage network |
| `JARVIS_S3_REGION` | `us-east-1` |
| `JARVIS_S3_BUCKET` | `jarvis-private` |
| `JARVIS_S3_ACCESS_KEY` | `jarvis-be`, limited to listing the bucket and reading, writing and deleting its objects |
| `JARVIS_S3_SECRET_KEY` | Generated BE password |

## Shared sign-in

Open the URLs printed by the launcher. Jarvis uses `/` and Chat uses `/chat/`.
To change the browser hostname, set `JARVIS_BROWSER_HOST` in the shell or
PyCharm run environment and rerun the launcher. Use a lowercase hostname
that resolves to 127.0.0.1, without a scheme, port or path. The launcher
supplies the default and records the selected name in `local/.state/browser.env`.
Update both registered redirect URLs if the hostname changes.

Jarvis keeps the `Secure` flag on sign-in, session and library cookies.
Use the default loopback name for HTTP development. A custom DNS alias
can resolve to the same IP and still be rejected by the browser for secure
cookies. Use HTTPS for such aliases.

The gateway publishes the workspace at `http://localhost:8080`. Bundled
sign-in uses two Dex instances backed by the same LDAP directory over
verified LDAPS. Both return the browser to the workspace on port 8080.

- Jarvis and Mattermost use `http://localhost:8080/mock/dex`. The
  Mattermost adapter redirects within that HTTP origin.
- Stock LibreChat uses `https://localhost:8443/mock/dex`. The launcher
  renders a separate client registration and mounts the public certificate
  in Chat through `NODE_EXTRA_CA_CERTS`. Only nginx mounts the private key.
  The browser may require trusting `local/.state/dex/tls.crt` for localhost.
  The launcher leaves the Mac trust store unchanged.

Keep `local/.state` private. Use disposable credentials on a trusted
development machine. Dex signing state is ephemeral, so sign in again
after restarting the corresponding issuer. The Chat issuer URL selects
the database and signing context shared by Chat and Jibre.

### OIDC group claims

Group authorization is always enabled. The launcher supplies
`OIDC_ADMIN_GROUP=/jarvis/admins` for the default development provider only. For other issuers,
set `OIDC_ADMIN_GROUP` in the Jarvis Docker run environment or shell.
Use the standard top-level `groups` array in both the signed ID token and UserInfo.
Both clients request `openid profile email groups`.

The signed ID token must contain an array of strings under that key with an
exact match, including case and leading slash, to grant administrator access.
Missing or malformed groups confer no admin privileges. Profile email has
no effect on administrator access.

### Sign in locally

Open [Management](http://localhost:8080/) and enter the LDAP username and
password on the local sign-in page. Use the `admin` fixture for administration.
You can sign in and configure groups before the first sync.

### Sign in with a custom OIDC issuer

Set `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` together in
the launcher environment on every run. Use a confidential client with
authorization code flow and PKCE S256. Allow the client to request the
`groups` scope and return group memberships in the ID token and UserInfo.
Set `OIDC_ADMIN_GROUP` (Helm `oidc.adminGroup`) to the exact admin group
identifier in the array.

For local Compose, register both callbacks on the same client.

- `http://<JARVIS_BROWSER_HOST>:8080/api/v1/auth/callback`
- `http://<JARVIS_BROWSER_HOST>:8080/chat/oauth/openid/callback`

**Rerun Jarvis Docker or `./local/start.sh` after changing the environment.**
A plain restart retains the old container settings. Jarvis and Chat
use the deployment registration directly. The launcher ignores old MongoDB
overrides. Each issuer keeps its own Chat database and signing context,
so switching issuers leaves previous conversations in their original database.

Jarvis uses signed ID token groups for admin access and login-based
onboarding. GS can find members of configured groups before they sign in.

## Choose which connectors are available

The launcher starts Slack, Cisco Jabber, Mattermost, Microsoft Teams and Telegram by
default. Each is available under **Overview → Connectors → Add**. Choose
a platform and save its settings to start sending and receiving. A running
connector has no platform credentials until an administrator supplies them.

To choose the active profiles, set `CONNECTORS_ENABLED` to a JSON array of IDs
(`slack`, `jabber`, `mattermost`, `teams`, `telegram`, `email`). Use `[]` to disable all connectors.

The launcher derives Compose profiles and the backend catalog from that list.
Use a full launch after changing it so the API is recreated and deselected
workers stop. This preserves saved accounts. The local Mattermost server is
separate from its connector and remains available for browser setup.
In **Overview → Connectors**, choose **Add** to configure an available
platform. Enabling a worker creates no connection and grants no credentials.

### Optional email worker

Email is off by default. To add it while keeping the five messaging
connectors, run the full launcher with this selection.

```bash
CONNECTORS_ENABLED='["slack","jabber","mattermost","teams","telegram","email"]' ./local/start.sh
```

The launcher includes `compose.email.yaml` only when selected. It connects
BE to `email_service` and MongoDB to `email_db`. Email uses the same private
worker and credential lookup paths as the messaging connectors. To disable
email, remove `email` from the list and run the full launcher again.

### Telegram connector

When Telegram is selected, the launcher includes `compose.telegram.yaml`.
For a custom trust bundle, set `TELEGRAM_CA_FILE` to an absolute path to a
readable PEM file. Compose mounts it read-only and sets `JARVIS_CA_FILE`.

In **Overview → Connectors**, add a Telegram configuration for each bot.
Enter the bot token there. The connector long-polls `api.telegram.org` and
needs no public webhook. It ignores group updates.

Configure a **Default** cohort for walk-ins. Anyone can send the bot a
private `/start` or ordinary message without a domain account, email or
sign-in. The enrollment message triggers the welcome only. Send another
message to start a conversation. Without Default, each new walk-in attempt
receives the configured error or its fallback. After adding Default, the
user sends a new message to enroll.

Jarvis recognizes the same verified numeric Telegram user ID across bots
within an organization. Authorization, conversations and delivery stay
separate for each bot and configuration.

In the skill’s **Allowed groups** table, choose a mode for each group,
including **Default**.

- **Available to pull** gives users access without mentioning the skill in the welcome.
- **Show as option** offers the skill in the welcome and requires a message.
  Only this mode lets you edit the message. Switching modes preserves the text.
- **Auto-push skill** adds a missing skill to the user’s native LibreChat
  skills without mentioning it in the welcome. It skips an existing skill
  with the same native name, including one the user has edited.

**Show as option** and **Auto-push skill** on Default apply at onboarding
to everyone, including directory users. Default uses its cohort priority
or comes last if no Default cohort exists. For each skill, the lowest
numeric priority wins across eligible rows. A winning **Available to pull**
row suppresses the offer or push. Directory groups without a configured
cohort do not participate. Equal priorities have no defined winner.

Users retain access to skills offered to them. A Default pull row alone
does not extend access to everyone. It applies to eligible Default walk-ins
with a configured Default cohort. Removing a row leaves existing personal
LibreChat skills intact. Skill settings do not change enrollment, LDAP membership
or access to other groups’ skills, agents or templates.

**Optional account linking.** Even after standalone enrollment, you can
sign in to Jarvis and choose **My Connections → Link Accounts**. Open the
one-time link in your own Telegram account and press **Start**. Return to
**My Connections** and compare the numeric Telegram ID with the one in
your private bot chat. If they match, enter the bot’s eight-digit code
on that signed-in page, check the ownership box and select **Confirm link**.
Keep the link and code private. Opening the link alone grants no domain
access. Linking applies to future DMs only. Earlier history and credentials
stay separate, and an existing domain link cannot be reassigned.

### Microsoft Teams connector

The launcher includes `compose.teams.yaml`
only when Teams is selected. Set `TEAMS_CA_FILE` to an absolute path to a
public PEM bundle to mount it read-only as `JARVIS_CA_FILE`.

In **Overview → Connectors**, open Teams, enter the dedicated username and
password, and select the Teams Web region. The default is `emea`. The other
options are `amer` and `apac`. Save the connector to apply the selection.
The connector uses Teams Web HTTP directly. It has no browser automation,
bot registration, operator app registration or personal history import.
Accounts requiring interactive authentication cannot sign in through this
flow. Microsoft Teams itself remains external.

## Try automatic onboarding with local LDAP

Use the default localhost settings. The local environment uses Docker Desktop and Python 3. On Apple Silicon,
Mattermost Team Edition runs its amd64 image under emulation.

| LDAP username | Password | Group |
| --- | --- | --- |
| `admin` | `admin` | `/jarvis/admins` |
| `engineer` | `engineer` | `/engineering` |
| `manager` | `manager` | `/management` |
| `jarvis` | `jarvis` | None (Mattermost service account) |

Use these disposable accounts on loopback only. Never expose these services to
a shared network or use it with production services.

- [Management](http://localhost:8080/) and [Chat](http://localhost:8080/chat/oauth/openid) use the same LDAP credentials through their respective Dex issuers. The directory assigns
  each fixture an address of the form `username@example.test`. Dex uses `mail` as its user identifier. Jarvis matches the trimmed,
  casefolded address within the organization.
- [Sign in to Mattermost with Dex](http://localhost:8080/local/mattermost/oauth/gitlab/login)
  using the same LDAP credentials. The local launcher registers a separate
  client and starts a private adapter for Team Edition’s GitLab OAuth interface.
  The adapter translates the requested scope and profile only for Mattermost.
  The LDAP username `admin` appears as `jarvis-owner`. With a custom issuer
  the adapter is off and local Mattermost uses native accounts.
- [phpLDAPadmin](http://localhost:8080/local/ldap/) uses the directory manager
  DN `cn=admin,dc=jarvis,dc=test`. Retrieve its separate generated password
  locally with `cat local/data/ldap/bind`. Edit group `member` values under
  `ou=groups`. Users live under `ou=people`. The directory is private to Docker.

### Set up the local workspace in the browser

A full `./local/start.sh` launch with bundled Dex creates the **Jarvis**
Mattermost team and provisions `admin` first, then `jarvis`, through Dex.
Both join the team. The launcher leaves existing passwords and teams intact.
It does not configure the Jarvis connector or enable onboarding presets.

1. [Sign in through Dex](http://localhost:8080/local/mattermost/oauth/gitlab/login)
   as `admin` with password `admin`. On a fresh server this first account
   is the Mattermost system administrator.
2. In a separate browser profile, sign in through Dex as `jarvis` with
   password `jarvis`. This is the dedicated service account. Invite the
   engineer and manager to the team as needed.
3. As the Mattermost administrator, open **System Console → User Management
   → Users**. For the dedicated account, select **Manage Roles** and grant
   permission to create personal access tokens. The local server already
   enables tokens. As the dedicated user, create a
   [personal access token](https://docs.mattermost.com/developer/personal-access-tokens)
   under **Profile → Security**. Keep it private.
4. Sign in to [Jarvis](http://localhost:8080/) as the LDAP administrator.
   Open **Overview → Connectors → Add → Mattermost**. Enter the public site URL
   `http://localhost:8080/local/mattermost` and the dedicated account's token.
   For an existing connection, keep its saved URL to preserve the instance identity.
   Verify the displayed account before saving. Enable receiving when the
   directory and team members are ready. Private loopback proxies in the API
   and connector containers forward only the Mattermost API path for that
   host. Only the local API and connector enable this loopback exception. Use HTTPS for other sites.
5. In **Overview → Groups → Add group**, search for `/engineering` or enter
   the ID manually before the first sync. Set priority `10`, enter a system
   prompt and choose **Save preset**. Saving starts automatic onboarding for
   that group. Repeat for `/management` with priority `20` if desired.

Every 30 seconds GS reads the names and IDs of all `groupOfNames` entries
under `ou=groups` over LDAPS. The local directory uses `cn` for both.
Groups appear as suggestions even with no presets. GS searches `ou=people`
only for members of configured groups. It escapes each configured ID and
substitutes it directly into `{group}` in the `memberOf` filter.
The onboarding worker checks every 10 seconds.
Mattermost resolves its own recipients. Leave platform IDs out of LDAP.

To exercise first contact, use the engineer or manager fixture. Sign in to
**Mattermost only** with the fixture email to provision the matching account and join
the Jarvis team. A directory record alone cannot receive a platform message.
If discovery happened before the account was ready, select the user in
**Overview** and choose **Onboard again** after provisioning. No previous DM,
personal connection or Jarvis login is required.

### Changing the sign-in provider

GS reads LDAP independently of the sign-in provider. Changing the issuer
selects a separate Chat database. The Jarvis identity stays the same while
the organization and normalized LDAP email stay the same.
See [LDAP identity](../docs/onboarding.md#ldap-identity).

Run `./local/start.sh` with the same defaults for new and existing local data.
After switching providers, sign in again to Jarvis. Chat sign-in requires an HTTPS issuer.
Only use trusted providers and messaging services that control account
email changes. Changing the normalized address creates a new identity.
Self-assigned or recycled addresses can allow impersonation. Never reuse
fixture addresses for different people.
A custom issuer disables local directory services by default. Set `LOCAL_LDAP=true`
to use that issuer with local LDAP fixtures on localhost.

## Resource library

Open **Resources** to see your native LibreChat skills. Jarvis matches
each skill by its native name and compares its checksum with the published
version. Pull a missing skill to add it to your LibreChat account. When
checksums differ, review your edits before choosing **Pull** to replace the
personal version. Automatic onboarding leaves it unchanged. Agents and
prompt templates keep their existing copy process.

Use a trusted OIDC provider that returns the current membership array under `groups` and
matching `sub` at its UserInfo endpoint. Compose requests the groups scope from custom issuers by default. Rerun the launcher
and sign in again so the new session has the required authorization.
An onboarding record alone cannot grant catalog access.
No extra Docker service or host port is required. See the
[resource library guide](../docs/resource-library.md) for access and copy behavior.

## Backend live reload

Run `./local/start.sh` once after switching to the development image. The
launcher builds the BE development target before starting the stack. The API,
indexer, scraper and onboarding worker share `jarvis-be:development`, separate
from the old `jarvis-be:local` image. Each mounts `be/jarvis` and `common/src`
read-only. The API alone also mounts `connector/alfred` read-only at
`/app/alfred_connector`. Its build uses the same directory as the
`alfred_connector` additional context. The development entrypoint reloads
each role on source changes.
Rerun the launcher after changing dependencies or the Dockerfile.

Published images use the production target with code copied into the image.
Keep source mounts local and deploy the version pinned by the release.

## Group sync live reload

The launcher builds `jarvis-gs:development` with the GS development target.
Compose mounts `gs/` and `common/src/` read-only. The development entrypoint
restarts the group sync loop when Python files change, including `loop.py`.
Rebuild after changing dependencies or the image entrypoint. Published
images use their packaged source without reload. A zero member count can
be normal even when the group catalog contains entries.

## Frontend live reload

Local Compose builds the FE development target. Vite watches the read-only
mounts for `fe/src`, `fe/index.html`, `fe/vite.config.ts` and `fe/public/branding`.
Compose mounts the repository’s `dist/` read-only at `/app/public/static`
for downloads under `/static/`. Treat everything in `dist/` as public.
Open the usual gateway
on port 8080. nginx forwards the `/__vite_hmr` WebSocket on the same origin.
The FE has no published host port. Site branding overrides mount under
`/app/public/branding`. Rebuild the FE image after dependency changes.
The production image continues to serve the built assets with nginx.

Set `SITE_BRANDING_DIR` to an absolute directory containing `site.json`,
`logo.svg` and `favicon.svg` to override the bundled files. The default
is `{"name":"Assistant"}`. The launcher accepts only `name`, a nonblank,
printable single-line string. Remove the obsolete `title` field.
The trimmed name supplies the backend and workers’ `SITE_NAME`, the Chat
manifest and the browser title suffix. Pages use `<page> | <name>` and
LibreChat receives `Chat | <name>` as `APP_TITLE`.
The gateway serves the manifest and icons without rewriting Chat HTML.
Rerun the launcher after changing the files to refresh all services.

## Connector, Jibre, MCP and customization reload

Compose mounts each enabled messaging connector’s `connector/<platform>/` directory
or Jibre’s `jibre/` directory at `/source` and `common/src` at `/shared`,
both read-only. The MCP service mounts only its own `mcp/` source at
`/source` and the same reload script. A Python supervisor polls Python files every
750 ms and stops the old process before starting its replacement. Allow active deliveries to finish
before editing a worker. The optional email worker uses its image entrypoint
and has no source mount. Relaunch to rebuild it after source changes.

The gateway watches `local/default.conf` and rerenders nginx configuration
on edits. The launcher renders `local/librechat.yaml` with the model and
base URL and mounts the result read-only at `/app/librechat.yaml`. Both
launch modes use the upstream LibreChat image and its default startup
command. Relaunch after changing the Chat template, dependencies, launcher,
supervisor or environment. Mock services and upstream data stores have no
source watchers.

## Scheduled Chats

In Chat, open Scheduled Chats and choose a saved agent you can access.
The local LibreChat template enables both use and creation under
`interface.schedules`. LibreChat runs the schedules itself. The launcher
does not create a schedule or change individual user accounts.

## Internal service URLs

Compose sets the browser origin separately from the service URLs that Docker
containers use. All six connectors inherit `JARVIS_URL` and `MONGO_URL` from
`x-connector-transport`. The API and onboarding worker inherit the private
Jibre endpoint, internal Chat endpoint and public Chat URL from
`x-chat-transport`. BE uses `JABBER_URL=http://jabber:8000`,
`TEAMS_URL=http://teams:8000` and `TELEGRAM_URL=http://telegram:8000` for
private service-account delivery. It posts JSON to `/message` or
`/onboarding` with the exact configuration in `X-Jarvis-Config-Id`.
Success means submission was accepted. Do not retry an unconfirmed send.

Compose builds [Slack](../connector/slack/README.md),
[Jabber](../connector/jabber/README.md), [Teams](../connector/teams/README.md),
[Telegram](../connector/telegram/README.md),
[Mattermost](../connector/mattermost/README.md) and [Email](../connector/email/README.md)
from the repository root so each image can install `common/`.

The launcher generates an independent 32-byte random key for each enabled
platform and reuses it from `local/.state/keys` on subsequent launches.
BE gets the enabled platform keys as a JSON object in `CONNECTOR_CREDENTIAL_KEYS`.
Each connector receives only its own `CREDENTIAL_KEY` and uses it to decrypt
records from `jarvis.connector_credentials` over its MongoDB network. These
keys protect stored credentials and never travel in HTTP headers. Keep the
key file private. Connectors do not receive the backend encryption key.

The local replica set runs without database authentication. Network isolation
does not enforce collection permissions. Use only disposable local data here.
For a site deployment, restrict each connector database principal to `find`
on `jarvis.connector_credentials`.

The API and onboarding worker reach stock LibreChat directly through
`LIBRECHAT_INTERNAL_URL=http://librechat:3080` on the private
`librechat_native` network. Both use the owner’s bearer for native skill
requests to `/api/skills`. LibreChat checks the owner’s skill permissions.

The launcher builds `jarvis-mcp:local` from `mcp/`. LibreChat calls the
single `jarvis` server at `http://mcp:8000/api/mcp` over `mcp_chat`.
Onboarding supplies each user’s `JARVIS_USER_KEY` through LibreChat’s
native plugin settings. LibreChat sends it as a bearer on each request.
Leave the placeholder in the template. No personal key belongs in Compose.

Authenticated users can discover tools before starting a turn. For tool
calls, LibreChat supplies the conversation, assistant response and parent
message IDs through `requestHeaders`. These IDs let MCP locate the turn.
They grant no permissions. Direct and programmatic calls require the same
owner checks. PRIVATE tools require database evidence of the owner's
current primary DM, interactive LibreChat UI turn or approved private
schedule revision. Missing evidence leaves the call PUBLIC. Leave optional
schedule `mcpConsent` disabled.

MCP uses `MONGO_URL` for Jarvis credentials and authorization records and
`LIBRECHAT_MONGO_URL` for native turn and schedule evidence. The latter
uses LibreChat's issuer-specific database name. Both use the existing
`mcp_db` network. The local replica set has no database access controls.
For authenticated deployments, restrict MCP to read access on the
collections listed in the [MCP configuration](../mcp/README.md).
MCP forwards the verified identity and personal bearer over
`mcp_tools` to `http://be:8002/internal/tools` for an independent owner and
permission check. Both services use the same organization and Chat URL.
For an active generation, MCP reads the native LibreChat job through
`LIBRECHAT_REDIS_URL` over `mcp_redis`. Only MCP and LibreChat's Redis
join this internal network. The launcher generates separate passwords
in `local/.state/keys`. Redis limits the `mcp` account to `HMGET` on
`::stream:{*}:job`. LibreChat adds the `::` separator even when
`REDIS_KEY_PREFIX` is empty. Leave `LIBRECHAT_REDIS_PREFIX` unset locally.
For a custom prefix, supply the same raw value to both services and match
`<prefix>::stream:{*}:job` in the ACL. The interpreter uses separate Redis.

All four MCP networks are internal. Neither the MCP endpoint nor its
`GET /health` route is published through nginx or a host port.

Set the scheme directly in each endpoint URL. HTTP needs no separate
permission. HTTPS verifies the server certificate. HTTP sends credentials
and content in cleartext, so use it only on trusted networks. Provider
and browser restrictions can still apply.

## Direct messages and invited chats

1. Use the bundled LDAP directory or configure a shared external OIDC
   provider for Jarvis and Chat.
2. In **Overview → Connectors** connect any combination of Cisco Jabber, Slack, Teams,
   Telegram and Mattermost. Configure a dedicated account for each. Saving
   activates the connection. For [Telegram](#telegram-connector), configure
   Default for private walk-ins.
   For Slack, grant `users:read` and `users:read.email` for account email lookup.
   For Jabber, enter the trusted XEP-0055 search service domain in the
   connector setup form. Without it, Jabber cannot verify users
   or deliver first-contact invitations. Keep the outbound allowlist in place.
3. Each connector resolves native senders and group members before forwarding
   inbound messages. The backend authorizes the resulting Jarvis identities.
   An editable name or message field cannot establish ownership.
4. Proactive onboarding uses the configured accounts independently.
   Telegram users initiate the private chat with the bot. Other connectors
   look up the recipient and open a direct channel if needed.
   Missing or ambiguous matches stop delivery to that recipient.

| Integration | Instance | Sender | Direct channel |
| --- | --- | --- | --- |
| Cisco Jabber | Lowercase XMPP hostname | Bare JID | Bare peer JID scoped to the service account |
| Telegram | Bot ID | Verified numeric Telegram user ID | Private chat ID |
| Slack | Workspace ID | Slack user ID | DM conversation ID |
| Mattermost | Verified site URL including path prefix | Mattermost user ID | Direct channel ID |

Enter the dedicated Jabber ID and trusted XMPP hostname in the admin UI.
Destination safety checks apply to every server. Use a trusted Cisco
certificate chain. The Jabber outbound recipient allowlist is independent of identity resolution. Never
share the service account with another connector instance.

**Routing contract.** A linked onboarding DM resumes its original chat. In a
supported invited group, one inbound message fans out to every verified
onboarded member with that chat active, including the sender when eligible.
Each member gets separate Chat history per channel, their own prompt
(original onboarding prompt when blank) and personal key. Discovery alone creates no chat.
Reopening a Mattermost DM keeps its history. A distinct channel starts fresh.

**Chat settings.** New groups start active under opt-out and inactive under
opt-in. Changing policy preserves existing choices. Search and toggle chats
individually or enable or disable the selected chats together. Direct messages
are independent. See [routing details](../docs/channel-routing.md).

**Group opt-in exceptions.** Set a launcher variable to a JSON array of
strings. Compose passes each list to its connector as `REQUIRE_OPT_IN_CHANNELS`.

| Launcher variable | Channel identifier | Compose default |
| --- | --- | --- |
| `MATTERMOST_REQUIRE_OPT_IN_CHANNELS` | Channel name | `["town-square","off-topic"]` |
| `SLACK_REQUIRE_OPT_IN_CHANNELS` | Slack conversation ID | `[]` |
| `JABBER_REQUIRE_OPT_IN_CHANNELS` | Bare room JID | `[]` |
| `TELEGRAM_REQUIRE_OPT_IN_CHANNELS` | Unused for private chats | `[]` |
| `TEAMS_REQUIRE_OPT_IN_CHANNELS` | Teams group chat ID | `[]` |

Matching groups start inactive at discovery, even under opt-out. The
connector sends `require_opt_in` with group discovery. Saved choices and
direct messages are unaffected. Set a list to `[]` to clear its exceptions
and rerun the launcher after changes.

**Platform access.** Enter trusted Cisco room service domains in Jabber setup,
one per line. Empty disables room
joins. Slack and Mattermost connectors call BE directly to
claim automatic and administrator-requested onboarding DMs and bind the channel before sending.
This is independent of agent execution.

**Recovery.** Connectors resume from acknowledged positions where server history
is available. Cisco archive recovery requires Message Archive Management on
the Jarvis account. Without it, messages during a disconnect may be unavailable.
This recovery never opens a personal Cisco session.

**Docker networking.** Connectors call `JARVIS_URL=http://be:8000` directly.
This listener serves only `/api/v1/internal/*` and `/api/v1/workers/*`.
nginx routes public API requests, including `/api/health`, to `be:8001` and
blocks the two private prefixes and `/api/mcp`. No BE port is published.
The bundled Graph scraper ingests in process. External producers still
authenticate. Use trusted containers only, since internal Jarvis calls
have no service bearer check.

For personal sends, BE posts only `user_id`, `config_id`, `channel` and
`text` to `http://<platform>:8091/send`. This port has no host mapping or
nginx route. A supported connector sends the first three fields to
`POST /api/v1/workers/{platform}/personal`. BE checks current ownership,
binding and permission and returns only a credential ID. The connector
checks the encrypted MongoDB record’s 60-second expiry, matching identifiers,
channel and send permission before sending. Unsupported connectors return
HTTP 501. There is no service-account fallback.

### Mattermost onboarding buttons

The bundled Mattermost server posts button clicks directly to
`http://mattermost:8081/api/mattermost/action` on the private mock network.
Its outbound allowlist includes the connector hostname. The existing
loopback proxy uses port 8080 for the local Mattermost API. Neither
connector port is published on the Mac.

For an external Mattermost server, set `MATTERMOST_ACTION_URL` to the full
callback URL reachable from that server. The Compose gateway routes only
`POST /api/mattermost/action` to the connector before handling general API
traffic. It uses connector port 8080 outside the mock overlay and 8081
with the mock. The default Docker hostname resolves only inside Compose.
For a remote server, expose the callback through a trusted reverse proxy
and use that URL. The local gateway stays bound to the Mac’s loopback.

The connector uses the read-only source mount for `worker.py` and its action
handler. `MONGODB_URI` points to the same local replica set as `MONGO_URL`.
Actions use `MONGODB_DATABASE=jarvis` and `ORG_ID=default`, matching the
local backend. Restrict database writes to the actions collection when
using separate database principals. Credential access remains read-only.

## Local LiteLLM

The local launcher starts [LiteLLM](http://localhost:8080/mock/litellm/ui/) through the gateway.
The gateway preserves `/mock/litellm` before forwarding to the private proxy.
Docker clients use the private proxy directly.
Sign in with `admin` / `admin`. Use these credentials only for isolated local
development. The database lives in `local/data/litellm`. Keep it with
`local/.state/keys`, which holds the generated database password, salt and
proxy master secret.

For OpenAI inference, supply `OPENAI_API_KEY` in the launcher environment or
put the key alone in `local/.state/openai-api-key` with mode `600`. The file
takes precedence. Run `./local/start.sh` again after changing it. The provider
key goes to the proxy only.

With bundled inference, the launcher supplies the private proxy address
and provisioning credential to BE. Activation generates a missing personal
key and syncs it to the verified Chat owner. The credential worker also
revisits existing enrolled users who are waiting for a key. Explicitly
revoked keys stay revoked. No manual LiteLLM account or key setup is needed.
Keep provider and proxy master keys out of personal settings.

For an external proxy, supply its own provisioning URL and credential
together. An external inference base or explicit provisioning setting
disables the bundled provisioning defaults. Chat receives only the
inference URL and uses the owner’s personal key.

## Agent execution and personal keys

Set these in the launch environment before starting Jarvis Docker.

| Variable | Purpose |
| --- | --- |
| `LITELLM_BASE_URL` | Trusted HTTP or HTTPS OpenAI-compatible inference base reachable from Chat, including any required path such as `/v1`. Defaults to `LITELLM_URL` when set. The local environment defaults to the bundled proxy. Without it, the reserved `https://litellm.invalid/v1` placeholder leaves inference unavailable. |
| `LIBRECHAT_MODEL` | Approved model alias for Chat, API agent creation and onboarding. All three use the `LiteLLM` endpoint. Defaults to `gpt-4o-mini`. |
| `LITELLM_URL` and `LITELLM_MASTER_KEY` | Optional backend provisioning base and secret for generating missing personal keys. The backend appends `/key/generate`. |

To supply your own personal key, use Jarvis Settings. The backend calls the native LibreChat
key API for the verified owner. The launcher renders a `LiteLLM`
custom endpoint with `user_provided`. Chat uses the owner’s credential
directly. Keep personal keys out of the launch environment and generated YAML.
A synced credential alone does not prove that LiteLLM will accept the model.

### Private authorization

Jarvis authorizes each operation against the active owner and task. Only
the API and onboarding worker receive `JIBRE_URL=http://jibre:8000`.
They reach Jibre over the internal `jibre_service` network. Jibre port 8000
is private and requires no service bearer.

Jibre exposes only `POST /v1/token`. The request body contains only
`email`. Jibre looks up the account through `MONGO_URI` on `jibre_db`
and returns `access_token` (a native LibreChat JWT), `expires_in` (60)
and `owner_id`. The caller checks that `owner_id` matches the expected
owner before sending the bearer directly to LibreChat’s native key, skill
or chat API. The token is reusable until it expires exactly 60 seconds after
issuance. Jibre stores no grants and has no HTTP connection to Chat.

Jibre and Chat share the same
`JWT_SECRET`, including the database suffix, through one Compose anchor.
Only Chat receives the refresh signing secret and credential encryption
key and IV. The gateway forwards Chat traffic to port 3080.

## Personal history imports

When installers are available, download the appropriate [Alfred desktop client](../alfred/README.md)
from the frontend. Place the installers in the repository’s `dist/alfred/`
directory using the filenames below. The local launcher creates `dist/`
if missing. It does not create installers.

| Platform | Download path |
| --- | --- |
| Windows | `/static/alfred/Alfred-Setup.exe` |
| macOS | `/static/alfred/Alfred.dmg` |
| Linux | `/static/alfred/alfred-linux` |

The gateway forwards `/static/alfred/` to the frontend and `/api/alfred/`
to the backend. Alfred initiates an authenticated WebSocket at
`/api/alfred/ws` for reverse MCP requests to its local proxy. The gateway
forwards the upgrade to `be:8001` and allows an hour between reads.
The Alfred connector runs inside the API, with no separate connector
service. When the browser opens `/?alfred_state=…`, the gateway serves the
frontend root without forwarding the query or logging the state. The
browser retains the state for sign-in.

No personal Cisco session is opened. Only user-selected exports are imported.
The standalone Alfred uploader requires an HTTPS deployment.
Use disposable transcripts only. Mattermost imports use the site saved by the administrator.

MongoDB runs as a single-node replica set. The mongo-init container exits after
initialization. MongoDB, Redis and Elasticsearch use internal Docker networking
without authentication. Use disposable development data on a trusted machine.
Stop the local stack in Docker Desktop to retain its data volumes.
