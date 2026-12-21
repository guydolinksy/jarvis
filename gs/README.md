# Directory group sync

Build the image with `docker build -f gs/Dockerfile -t jarvis-gs .` from the repository root. The image installs the local `common/` package and runs `python -m gs.gs` once. Schedule with CronJob concurrency policy `Forbid` and allow enough time for a full scan and retries before expiry.

Supply these environment variables through deployment configuration. Use secrets for MongoDB credentials, the Fernet key and directory credentials.

| Variable | Value |
| --- | --- |
| MONGO_URL | Transaction-capable MongoDB deployment, same `jarvis` database as BE. Read groups, people and user_deletions, update/upsert people and update onboarding. |
| ENCRYPTION_KEY | Same Fernet key as BE |
| ORG_ID | Same organization as BE, default `default` |
| OIDC_ISSUER | Same issuer as BE, trailing slash stripped |
| GS_TTL | Observation lifetime in seconds, default 900, minimum 60 |
| GS_PROVIDER | `ldap` or `keycloak` |
| GS_CA_FILE | Optional mounted CA certificate bundle path |
| GS_GROUP_MAP | Optional JSON object mapping monitored group IDs to directory identifiers, default `{}` |

For Keycloak set `KC_URL` (HTTPS server base), `KC_REALM`, `KC_CLIENT_ID` and `KC_CLIENT_SECRET`. The service account needs permission to read groups and members through the Admin API. Map groups to IDs or absolute paths. The Keycloak user ID must equal the OIDC subject.

For LDAP set `LDAP_URL` (LDAPS), `LDAP_BIND_DN`, `LDAP_BIND_PASSWORD`, `LDAP_BASE_DN`, `LDAP_USER_FILTER` (for example `(&(objectClass=person)(memberOf={group}))`), `LDAP_SUBJECT_ATTR` and `LDAP_NAME_ATTR`. The group value is filter-escaped. Choose an immutable string subject matching OIDC. Set `DEX_CONNECTOR_ID` only when Dex encodes that value with its connector ID. The special attribute `DN` selects the entry DN.

GS encrypts a single trusted directory email for connector lookups. Keycloak must report `emailVerified=true`. LDAP uses `LDAP_EMAIL_ATTR` (default `mail`). Use an administrator-controlled attribute or set it to an empty string to disable email collection. Missing, ambiguous or conflicting addresses clear the stored email without dropping group membership. The issuer and immutable subject remain the account key.

GS collects every enabled group before publishing. A failed scan or changed group plan aborts publication. An empty successful plan expires all prior GS members in scope. Removal clears membership and revokes onboarding verification. GS removes legacy platform mappings from its snapshots. BE owns enrollment and invitation scheduling. Each connector resolves its own incoming senders and outgoing recipients, including first contact. GS preserves activity and personal settings.

## Permanent account deletion

Each publication transaction reads the deletion records for the configured organization and issuer. Pending and completed deletions exclude that subject from updates and from the published count, even if the directory still returns the account. The backend owns cleanup and must retain the scoped deletion marker. GS never changes the external directory. A new immutable subject represents a different account.

## Local Compose scheduling

Override the image command with `[python, -m, gs.loop]` for local development. This runs immediately and waits `GS_INTERVAL` seconds (default 30) after each scan, including failed attempts. Use one replica. Logs show a member count after each successful publication. An empty enabled group list produces zero members without querying LDAP. To exercise the directory, enable a matching onboarding preset first.

For Dex LDAP sign-in, match `DEX_CONNECTOR_ID` to the connector's `id` and `LDAP_SUBJECT_ATTR` to its `userSearch.idAttr`. Set `OIDC_ISSUER` to the full public issuer URL, including the gateway path. With `groupOfNames`, configure the directory to maintain the reverse `memberOf` attribute on user entries. For example, `(&(objectClass=inetOrgPerson)(memberOf=cn={group},ou=groups,dc=example,dc=test))` matches a preset named `/engineering` to the group whose CN is `/engineering`. GS and Dex must use the same membership data.
