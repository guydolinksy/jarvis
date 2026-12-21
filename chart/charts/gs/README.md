# Group synchronization

Set `gs.enabled: true` in the parent Jarvis chart to enable the CronJob.
The job uses the default command of `gs.image` and connects directly to the
Jarvis MongoDB database. Mirror `jarvis-gs` alongside the other release images
for offline sites. Set `global.imagePrefix` or override `gs.image.prefix`.

Example parent values for LDAP group membership

```yaml
gs:
  enabled: true
  orgId: "default"
  databaseSecret: jarvis-gs-db
  directorySecret: jarvis-gs
  ldap:
    url: ldaps://directory.example.org
    baseDN: ou=people,dc=example,dc=org
    groupBaseDN: ou=groups,dc=example,dc=org
    userFilter: "(&(objectClass=person)(memberOf={group}))"
    emailAttribute: mail
```

Create the following Secrets in the release namespace. Only the indicated keys
are consumed.

- `gs.databaseSecret` supplies `MONGO_URL` with dedicated database credentials
  and `ENCRYPTION_KEY` matching Jarvis. Match the API database and organization.
- `gs.directorySecret` supplies `LDAP_BIND_DN` and `LDAP_BIND_PASSWORD`.
  Keep both bind credentials out of Helm values.
- Optional `gs.caSecret` supplies only `ca.crt` for directory TLS.

Set `gs.ldap.url` to an LDAPS URL and
`gs.ldap.baseDN` to the user search base. Keep the `{group}` placeholder in
`userFilter`. Configure `nameAttribute` and `emailAttribute` (default `mail`).

GS discovers group names and IDs even before any presets exist. Set these
values under `gs.ldap` to control the directory search.

| Value | Environment variable | Default |
| --- | --- | --- |
| `groupBaseDN` | `LDAP_GROUP_BASE_DN` | `baseDN` (`LDAP_BASE_DN`) |
| `groupFilter` | `LDAP_GROUP_FILTER` | <code>(&#124;(objectClass=group)(objectClass=groupOfNames)(objectClass=groupOfUniqueNames)(objectClass=posixGroup))</code> |
| `groupIdAttribute` | `LDAP_GROUP_ID_ATTR` | `dn` uses the entry DN |
| `groupNameAttribute` | `LDAP_GROUP_NAME_ATTR` | `cn` |

GS never enumerates users. It queries members only for configured groups.
Every configured group automatically participates in onboarding. Choose an ID
attribute whose values work directly in `userFilter`. For the example above,
use the full DN, such as `cn=engineering,ou=groups,dc=example,dc=org`.
GS escapes the exact configured ID as an LDAP filter value before substituting
it into `{group}`. Do not pre-escape the ID for the filter.

## Email identity

Sign-in trusts the authenticated account email without requiring an LDAP
lookup, synchronized person or preset. Jarvis trims and case-folds the address
and uses `digest(org, "email", normalize_email(email))` as the internal key.
Connector lookups require an unambiguous match.

A changed email creates a new identity. Never silently transfer existing account
bindings. Reusing an address can expose the previous holder's identity, and
self-assigned addresses can enable impersonation. Restrict changes to trusted
administrators and avoid recycling addresses. Email verification flags are
not required. An email match alone grants no administrative access.

## Add group catalog

Presets and catalog entries use the organization and group ID. The catalog
key is `digest(org, group_id)`.

Grant the GS database user insert, update and delete privileges on
`discovered_groups` in the Jarvis database alongside its existing permissions.
GS writes the organization’s group names and IDs directly to MongoDB.
The API reads fresh catalog entries there for searchable suggestions in
**Add group**. You can enter an ID manually before the first sync.

## Membership and invitations

GS refreshes configured group memberships. Slack, Jabber, Teams and
Mattermost each resolve incoming senders and proactive invitation recipients
within their own instance. Invitations require no previous conversation or
LibreChat account. Reject missing or ambiguous matches.
Allow each enabled connector to reach its platform lookup endpoints through
`network.httpsTo` or `network.egressByComponent`. Keep platform credentials
out of the GS directory Secret.

The default schedule runs every five minutes without overlap. Set
`gs.ttlSeconds` (GS_TTL, default 900) longer than the refresh interval
plus expected runtime. Only the API and onboarding receive GS_ENABLED.
They consume fresh people records from source `gs` and handle enrollment
and invitations.

With chart network policies enabled, GS has no ingress. Default egress allows
DNS, MongoDB and LDAPS. Restrict destinations with
`gs.mongoTo` and `gs.directoryTo` NetworkPolicy peer lists. Empty lists
allow any destination on those ports. To use custom rules replace the full
list with `network.egressByComponent.gs`, including DNS. Shared
`network.additionalEgress` does not apply to GS.
