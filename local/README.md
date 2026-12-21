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

The nginx gateway binds only to 127.0.0.1 on port 8080. It forwards /api to Jarvis, strips /chat before proxying to Chat and serves the frontend at /. Local HTTP requires no certificate or
Keychain change. Keep `local/.state` private with the database volumes.
Dex uses HTTP on loopback. The directory connection uses verified LDAPS.

The default localhost launcher uses [Dex and LDAP](#try-automatic-onboarding-with-mock-ldap).
Set `MOCK_LDAP=false` for the separate [oidcmock.dev](https://oidcmock.dev/) flow.
Use disposable data only. The public mock lets anyone choose test claims.
Start a new login from Jarvis each time. Leave the generated state, nonce,
PKCE challenge and redirect URL intact. For the public mock registration, use
`jarvis-local`, the disposable mock secret `test-client-secret` and
`client_secret_post` for Jarvis.

### Group claims for the mock and Keycloak

Group authorization is always enabled. The launcher supplies
`OIDC_ADMIN_GROUP=/jarvis/admins` for the mock only. For other issuers,
set `OIDC_ADMIN_GROUP` in the Jarvis Docker run environment or shell.
Set `OIDC_GROUPS_CLAIM` to the literal top-level JSON key used in both
the signed ID token and UserInfo. It defaults to `groups`. For example,
with `OIDC_GROUPS_CLAIM=memberOf`, replace `"groups"` with `"memberOf"`
in both mock responses below. Dots in a key do not traverse nested objects.
The requested scope stays `groups` except for the public mock, which omits it.

The signed ID token must contain an array of strings under that key with an
exact match, including case and leading slash, to grant administrator access.
Missing or malformed groups confer no admin privileges. Profile email has
no effect on administrator access.

### Sign in with the mock OIDC provider

These steps apply only to `MOCK_LDAP=false` with no custom issuer.

1. Open [Management](http://localhost:8080/) and click **Sign in with SSO**.
2. On oidcmock.dev, open **ID Token → ID Token Payload**. Update the existing
   `email` and add `name`, `email_verified` and `groups` as shown below.
   **Merge these fields into the existing JSON. Leave the generated `sub`
   and all other fields unchanged.**

   ```json
   {
     "name": "Example User",
     "email": "user@example.test",
     "email_verified": true,
     "groups": [
       "/jarvis/admins",
       "/engineering",
       "/devops",
       "/project-alpha"
     ]
   }
   ```

3. Open **Userinfo Endpoint → Userinfo Response Payload**. Merge the same
   four fields into the existing JSON, keeping the generated `sub` intact.
4. Click **Authorize**. No changes are needed on any other tab, including
   **Access Token**.

With the default mock settings, membership in `/jarvis/admins` grants admin
access. Jarvis opens **Organization overview** after a successful admin login.

### Keycloak backed by LDAP

1. Under **User federation**, open the LDAP provider and add a **Group LDAP
   Mapper** for the directory's groups DN and membership schema. Sync the
   groups and check the user's memberships in Keycloak.
2. Create an OpenID Connect client scope named `groups`, attach it to the
   Jarvis client as an optional scope, and add a **Group Membership** mapper
   to it. Set **Token Claim Name** to the configured key (default `groups`). Enable **Full group path**,
   **Add to ID token** and **Add to userinfo**. Jarvis uses the access token
   to call UserInfo and does not need group claims in the access token itself.
3. In the client's **Client scopes → Evaluate**, select a user and request
   `groups`. Inspect the generated ID token and UserInfo. Use the exact
   admin path from the array for `OIDC_ADMIN_GROUP` (Helm `oidc.adminGroup`).
   Set group-based onboarding rules to the other paths as needed.
4. Set `OIDC_ISSUER` (the realm issuer URL), `OIDC_CLIENT_ID` and
   `OIDC_CLIENT_SECRET` together in the launcher environment on every run.
   Use a confidential client with Standard Flow and PKCE S256.

For local Compose, register both callbacks on the same client.

- `http://<JARVIS_BROWSER_HOST>:8080/api/v1/auth/callback`
- `http://<JARVIS_BROWSER_HOST>:8080/chat/oauth/openid/callback`

**Rerun Jarvis Docker or `./local/start.sh` after changing the environment.**
A plain restart retains the old container settings. Jarvis and Chat
use the deployment registration directly. The launcher ignores old MongoDB
overrides. Each issuer keeps its own Chat database and signing context,
so switching issuers leaves previous conversations in their original database.

Jarvis uses signed ID token groups for admin access and login-based
onboarding. GS discovers LDAP members before their first sign-in.

## Try automatic onboarding with mock LDAP

Run `./local/start.sh` or **Jarvis Docker** with the default localhost
settings. The mock uses Docker Desktop, Python 3 and curl. On Apple Silicon,
Mattermost Team Edition runs its amd64 image under emulation.

| LDAP username | Password | Group |
| --- | --- | --- |
| `admin` | `admin` | `/jarvis/admins` |
| `engineer` | `engineer` | `/engineering` |
| `manager` | `manager` | `/management` |

Use these disposable accounts on loopback only. Never expose the mock to
a shared network or use it with production services.

- [Management](http://localhost:8080/) and [Chat](http://localhost:8080/chat/oauth/openid)
  share the Dex OIDC issuer. The local Chat image permits HTTP only for
  this specific mock issuer. [Dex discovery](http://localhost:8080/mock/dex/.well-known/openid-configuration)
  advertises `http://dex.localhost:8080/mock/dex`.
- [Mattermost sign-in](http://localhost:8080/mock/mattermost/oauth/gitlab/login)
  uses the same Dex credentials. Team Edition uses its GitLab OAuth interface.
  The local gateway maps the requested scope and a private adapter converts
  Dex UserInfo to the expected profile. The LDAP login `admin` appears as
  `jarvis-owner` in Mattermost. The [team](http://localhost:8080/mock/mattermost/jarvis)
  includes all three users and a dedicated Jarvis account.
- [phpLDAPadmin](http://localhost:8080/mock/ldap/) uses the directory manager
  DN `cn=admin,dc=jarvis,dc=test`. Retrieve its separate generated password
  locally with `cat local/data/ldap/bind`. Edit group `member` values under
  `ou=groups`. Users live under `ou=people`. The directory is private to Docker.

On first startup `mock/connect.py` creates the local Mattermost team,
connects the dedicated Jarvis account and configures engineering and management
presets. The engineer and manager have Mattermost accounts before they contact
Jarvis. The bootstrap does not sign them in to Jarvis or Chat.

GS reads directory users and monitored memberships over verified TLS every
30 seconds. The onboarding worker checks for new members every 10 seconds.
Mattermost resolves its own recipients. Leave platform IDs out of LDAP.

To exercise first contact, create an LDAP user with
`docker exec jarvis-mock-ldap-1 sh /opt/mock/add-user demo-004 /engineering`.
The generated password is in `local/data/ldap/demo-password`. Sign in to
**Mattermost only** through Dex to provision the matching account and join
the Jarvis team. A directory record alone cannot receive a platform message.
If discovery happened before the account was ready, select the user in
**Overview** and choose **Onboard again** after provisioning. No previous DM,
personal connection or Jarvis login is required.

Data lives in ignored `local/data/` subdirectories. Keep `local/.state/keys`
with these databases. Use `MOCK_LDAP=false ./local/start.sh` for the independent
public mock. A custom issuer also disables the local mock
by default.

## Resource library

Use a trusted OIDC provider that returns the current membership array under the configured key and
matching `sub` at its UserInfo endpoint. Compose requests the groups scope from Keycloak by default. Rerun the launcher
and sign in again so the new session has the required authorization.
The default public mock does not advertise the groups scope. A successful
mock login or an onboarding record alone cannot grant catalog access.
No extra Docker service or host port is required. See the
[resource library guide](../docs/resource-library.md) for access and copy behavior.

## Internal service URLs

Compose sets the browser origin separately from the service URLs that Docker
containers use. The three connectors inherit `JARVIS_URL` from
`x-connector-transport`. The API and onboarding worker inherit the private
Jibre and Chat endpoints from `x-chat-transport`. Only the API needs
the Jabber MCP endpoint.

The API uses `LIBRECHAT_INTERNAL_URL` on port 3080 for skills. The restricted
listener on port 3091 handles delegated chat and key operations.

Set the scheme directly in each endpoint URL. HTTP needs no separate
permission. HTTPS verifies the server certificate. HTTP sends credentials
and content in cleartext, so use it only on trusted networks. Provider
and browser restrictions can still apply.

## Direct messages and invited chats

1. Configure deployment sign-in and group onboarding with a common OIDC issuer for
   Jarvis and Chat.
2. In Settings connect any combination of a Cisco server, Slack workspace and
   Mattermost server. Configure a dedicated Jarvis account for each. Leave
   receiving disabled until the identity source and monitored group are ready.
   For Slack, grant `users:read` and `users:read.email` for confirmed email lookup.
   For Jabber, set `JABBER_SEARCH_JID` to your trusted XEP-0055 directory
   service before starting Compose. Without it, Jabber cannot verify users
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
| Mattermost | Configured HTTP or HTTPS origin | Mattermost user ID | Direct channel ID |

Supply JABBER_HOSTS to the API as a JSON array of trusted domain=host pairs,
for example `["example.org=xmpp.example.org"]`. Use a trusted Cisco certificate
chain. Set MATTERMOST_URL to the authorized Mattermost site root. The Jabber
outbound recipient allowlist is independent of identity resolution. Never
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

**Platform access.** Set `JABBER_MUC_DOMAINS` to a comma-separated list of
trusted room service domains for supported Cisco rooms. Empty disables room
joins. The Docker-only gateway permits Slack and Mattermost connectors to
claim automatic and administrator-requested onboarding DMs and bind the channel before sending.
This is independent of agent execution.

**Recovery.** Connectors resume from acknowledged positions where server history
is available. Cisco archive recovery requires Message Archive Management on
the Jarvis account. Without it, messages during a disconnect may be unavailable.
This recovery never opens a personal Cisco session.

**Docker networking.** The gateway accepts connector API requests on private
HTTP port 8444. It is not published on the host. Each connector uses its own
network and service credentials. The internal Jabber MCP endpoint accepts
authorized outbound requests from the backend. No platform mocks are included.

## Local LiteLLM

The default mock starts [LiteLLM](http://localhost:4000/ui/) on loopback.
Sign in with `admin` / `admin`. Use these credentials only for isolated local
development. The database lives in `local/data/litellm`. Keep it with
`local/.state/keys`, which holds the generated database password, salt and
proxy master secret.

For OpenAI inference, supply `OPENAI_API_KEY` in the launcher environment or
put the key alone in `local/.state/openai-api-key` with mode `600`. The file
takes precedence. Run `./local/start.sh` again after changing it. The provider
key goes to the proxy only. Leave `LITELLM_MASTER_KEY` and `LITELLM_URL`
unset to keep automatic personal key generation disabled.

On a new empty database, create `engineer` and `manager` manually in LiteLLM
as internal users with matching IDs and addresses `engineer@example.test`
and `manager@example.test`. Disable automatic key creation for each.
The launcher never recreates them or issues personal keys. An administrator
must separately authorize a virtual key before a user can run inference.
Use that personal key in Settings. Keep the provider and proxy master keys
out of personal settings.

## Agent execution and personal keys

Set these in the launch environment before starting Jarvis Docker.

| Variable | Purpose |
| --- | --- |
| `LITELLM_BASE_URL` | Trusted HTTP or HTTPS OpenAI-compatible inference base reachable from Chat, including any required path such as `/v1`. Defaults to `LITELLM_URL` when set. The LDAP mock defaults to `http://mock-litellm:4000/v1`. Outside the mock the reserved `https://litellm.invalid/v1` placeholder leaves inference unavailable. |
| `LIBRECHAT_MODEL` | Approved model alias available to each owner. Defaults to `gpt-4o-mini`. |
| `LITELLM_URL` and `LITELLM_MASTER_KEY` | Optional backend provisioning base and secret for generating missing personal keys. The backend appends `/key/generate`. |

Save personal keys in Jarvis Settings. The backend uses Chat’s native
key API for the matching owner. The launcher renders a `LiteLLM`
custom endpoint with `user_provided`. Chat uses the owner’s credential
directly. Keep personal keys out of the launch environment and generated YAML.
A synced credential alone does not prove that LiteLLM will accept the model.

### Private authorization

Jarvis authorizes each operation against the active owner and task. The API
and onboarding worker call `POST http://jibre:8000/v1/token` over the internal
`jibre_service` network using the launcher-generated `JIBRE_TOKEN`. Each
request names one owner, OIDC subject and purpose (`keys` or `chat`). The
returned opaque token expires after 60 seconds and can be used once. Never
log these tokens or use them as browser sessions.

Only the API and onboarding worker receive `LIBRECHAT_API_URL=http://librechat:3091`.
They reach Chat on the internal `librechat_api` network. The gateway
forwards browser requests to port 3080 only. Neither port 3091 nor Jibre’s
port 8000 is published on the host. The listener binds all container
interfaces, so token validation remains necessary on every request.

Chat v0.8.9 loads `jibre/jibre-auth.cjs` read-only at
`/app/api/jibre-auth.cjs` through `NODE_OPTIONS`. Keep Jibre and Chat
on the same issuer-specific Mongo database for token verification. Only
Chat receives its JWT secrets and credential encryption key. Recreate
the services with the launcher after changing the extension or issuer.

[Automated turns](../docs/channel-routing.md#agent-execution) use the restricted
`jarvis-inbound` MCP connection at `/api/mcp/inbound`. Interactive chats retain
the normal Jarvis MCP. Responses stay in Chat.

## Personal history imports

For personal exports, create an Alfred upload
token under Connections. See [the independent local importer](../../alfred/apps/alfred-jabber/README.md).
No personal Cisco session is opened. Only user-selected exports are imported.
The standalone Alfred uploader requires an HTTPS deployment.
Use disposable transcripts only. Set MATTERMOST_URL for Mattermost deployments.

MongoDB runs as a single-node replica set. The mongo-init container exits after
initialization. MongoDB, Redis and Elasticsearch use internal Docker networking
without authentication. Use disposable development data on a trusted machine.
Stop the Dex stack in Docker Desktop. For the public mock, stop with `OIDC_ADMIN_GROUP="${OIDC_ADMIN_GROUP:-/jarvis/admins}" docker compose --env-file local/.state/browser.env --env-file local/.state/keys down` to keep named volumes.
