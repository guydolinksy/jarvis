# Local Docker Desktop

Run `./local/start.sh` from the project root on macOS with Docker Desktop running.
The script uses Bash, Python 3 and OpenSSL. Select **Jarvis Docker** in PyCharm
for the same launch. The release script publishes artifacts and is unrelated.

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

The launcher starts Slack, Cisco Jabber, Mattermost and Microsoft Teams by
default. Each is available under **Overview → Connectors → Add**. Choose
a platform and complete its setup before enabling the service. A running
connector has no platform credentials until an administrator supplies them.

To run a subset, set `CONNECTORS_ENABLED` to a JSON array of platform IDs
(`slack`, `jabber`, `mattermost`, `teams`). Use `[]` to disable all four.

The launcher derives Compose profiles and the backend catalog from that list.
Use a full launch after changing it so the API is recreated and deselected
workers stop. This preserves saved accounts. The local Mattermost server is
separate from its connector and remains available for browser setup.
In **Overview → Connectors**, choose **Add** to configure an available
platform. Enabling a worker creates no connection and grants no credentials.

### Microsoft Teams connector

The launcher includes `compose.teams.yaml`
only when Teams is selected. Set `TEAMS_CA_FILE` to an absolute path to a
public PEM bundle to mount it read-only as `JARVIS_CA_FILE`. The launcher
generates separate configuration and MCP tokens in `local/.state/keys`.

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
read-only. The development entrypoint reloads each role on source changes.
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
mounts for `fe/src`, `fe/index.html` and `fe/public`. Open the usual gateway
on port 8080. nginx forwards the `/__vite_hmr` WebSocket on the same origin.
The FE has no published host port. Site branding overrides mount under
`/app/public/branding`. Rebuild the FE image after dependency or Vite config
changes. The production image continues to serve the built assets with nginx.

## Connector, Jibre and customization reload

The launcher uses the same images for the enabled connectors and Jibre as
before. Compose mounts each service directory at `/source` and `common/src`
at `/shared`, both read-only. A Python supervisor polls Python files every
750 ms and stops the old process before starting its replacement. This also
applies to Slack, Teams and Jabber when enabled. Allow active deliveries to finish
before editing a worker.

The gateway watches `local/default.conf` and rerenders nginx configuration
on edits. The launcher renders `local/librechat.yaml` with the model and
base URL and mounts the result read-only at `/app/librechat.yaml`. Both
launch modes use the upstream LibreChat image and its default startup
command. Relaunch after changing the Chat template, dependencies, launcher,
supervisor or environment. Mock services and upstream data stores have no
source watchers.

## Internal service URLs

Compose sets the browser origin separately from the service URLs that Docker
containers use. All four connectors inherit `JARVIS_URL` and `MONGO_URL` from
`x-connector-transport`. The API and onboarding worker inherit the private
Jibre endpoint, internal Chat endpoint and public Chat URL from
`x-chat-transport`. Only the API needs
the Jabber and Teams MCP endpoints.

Compose builds Slack, Jabber, Teams and Mattermost from the repository root so each
image can install `common/`. Each connector has a private network to MongoDB.
The backend supplies policy and a credential ID. The connector reads that ID
from `jarvis.connector_credentials` and opens the encrypted service credential
using its own configuration bearer. Keep the backend encryption key private.

The local replica set runs without database authentication. Network isolation
does not enforce collection permissions. Use only disposable local data here.
For a site deployment, restrict each connector database principal to `find`
on `jarvis.connector_credentials`.

The API and onboarding worker reach stock LibreChat directly through
`LIBRECHAT_INTERNAL_URL=http://librechat:3080` on the private
`librechat_native` network. The API also uses this endpoint for skills.

Set the scheme directly in each endpoint URL. HTTP needs no separate
permission. HTTPS verifies the server certificate. HTTP sends credentials
and content in cleartext, so use it only on trusted networks. Provider
and browser restrictions can still apply.

## Direct messages and invited chats

1. Use the bundled LDAP directory or configure a shared external OIDC
   provider for Jarvis and Chat.
2. In **Overview → Connectors** connect any combination of Cisco Jabber, Slack, Teams and
   Mattermost. Configure a dedicated Jarvis account for each. Leave
   receiving disabled until the identity source and monitored group are ready.
   For Slack, grant `users:read` and `users:read.email` for account email lookup.
   For Jabber, enter the trusted XEP-0055 search service domain in the
   connector setup form. Without it, Jabber cannot verify users
   or deliver first-contact invitations. Keep the outbound allowlist in place.
3. Each connector resolves native senders and group members before forwarding
   inbound messages. The backend authorizes the resulting Jarvis identities.
   An editable name or message field cannot establish ownership.
4. Enable receiving for services that should handle incoming messages.
   Proactive onboarding uses the enabled dedicated accounts independently.
   Each connector looks up the recipient and opens a direct channel if needed.
   Missing or ambiguous matches stop delivery to that recipient.

| Integration | Instance | Sender | Direct channel |
| --- | --- | --- | --- |
| Cisco Jabber | Lowercase XMPP hostname | Bare JID | Bare peer JID scoped to the service account |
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

**Docker networking.** Compose sets `JARVIS_URL=http://be:8000` for all four
connectors. Each calls BE directly on its own service network using its own
credentials. BE has no published host port. nginx denies browser requests to
`/api/v1/internal/` and `/api/v1/workers/`. The internal Jabber and Teams MCP endpoints accept
authorized outbound requests from the backend. Teams uses `http://teams:8000/mcp`
without publishing port 8000 to the host.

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
| `LIBRECHAT_MODEL` | Approved model alias available to each owner. Defaults to `gpt-4o-mini`. |
| `LITELLM_URL` and `LITELLM_MASTER_KEY` | Optional backend provisioning base and secret for generating missing personal keys. The backend appends `/key/generate`. |

To supply your own personal key, use Jarvis Settings. The backend calls the native LibreChat
key API for the verified owner. The launcher renders a `LiteLLM`
custom endpoint with `user_provided`. Chat uses the owner’s credential
directly. Keep personal keys out of the launch environment and generated YAML.
A synced credential alone does not prove that LiteLLM will accept the model.

### Private authorization

Jarvis authorizes each operation against the active owner and task. Only
the API and onboarding worker receive `JIBRE_URL=http://jibre:8000`.
They authenticate with the launcher-generated `JIBRE_TOKEN` over the
internal `jibre_service` network. Port 8000 is private.

Jibre exposes only `POST /v1/token`. The request body contains only
`email`. Jibre looks up the account through `MONGO_URI` on `jibre_db`
and returns `access_token` (a native LibreChat JWT), `expires_in` (60)
and `owner_id`. The caller checks that `owner_id` matches the expected
owner before sending the bearer directly to LibreChat’s native key or
chat API. The token is reusable until it expires exactly 60 seconds after
issuance. Jibre stores no grants and has no HTTP connection to Chat.

Jibre and Chat share the same
`JWT_SECRET`, including the database suffix, through one Compose anchor.
Only Chat receives the refresh signing secret and credential encryption
key and IV. The gateway forwards Chat traffic to port 3080.

## Personal history imports

For personal exports, create an Alfred upload
token under Connections. See [the independent local importer](../../alfred/apps/alfred-jabber/README.md).
No personal Cisco session is opened. Only user-selected exports are imported.
The standalone Alfred uploader requires an HTTPS deployment.
Use disposable transcripts only. Mattermost imports use the site saved by the administrator.

MongoDB runs as a single-node replica set. The mongo-init container exits after
initialization. MongoDB, Redis and Elasticsearch use internal Docker networking
without authentication. Use disposable development data on a trusted machine.
Stop the local stack in Docker Desktop to retain its data volumes.
