# LDAP group sync

Build the image with `docker build -f gs/Dockerfile -t jarvis-gs .` from the repository root. The image installs the local `common/` package and runs `python -m gs.gs` once. Schedule with CronJob concurrency policy `Forbid` and allow enough time for a full scan and retries before expiry.

Supply these environment variables through deployment configuration. Use secrets for MongoDB credentials, the Fernet key and directory credentials.

| Variable | Value |
| --- | --- |
| MONGO_URL | Transaction-capable MongoDB deployment, same `jarvis` database as BE. Read cohorts and people, update/upsert people and update onboarding. Grant insert, update and delete on discovered_groups. |
| ENCRYPTION_KEY | Same Fernet key as BE |
| ORG_ID | Same organization as BE, default `default` |
| GS_TTL | Observation lifetime in seconds, default 900, minimum 60 |
| GS_CA_FILE | Optional mounted CA certificate bundle path |

## Helm configuration

Configure the LDAPS endpoint, user search base, membership filter and attributes under `gs.ldap` in `values.yaml`. Set `gs.directorySecret` to the name of an existing Kubernetes Secret in the release namespace containing `LDAP_BIND_DN` and `LDAP_BIND_PASSWORD`. Keep both credentials out of values files. Grant the bind account read access to the group IDs and names, relevant user entries and their membership attributes. Use `gs.caSecret` for a private CA.

This example uses full group DNs as configured group IDs.

```yaml
gs:
  enabled: true
  directorySecret: jarvis-gs-ldap
  ldap:
    url: ldaps://ldap.example.org:636
    baseDN: ou=people,dc=example,dc=org
    groupBaseDN: ou=groups,dc=example,dc=org
    userFilter: "(&(objectClass=person)(memberOf={group}))"
    nameAttribute: displayName
    emailAttribute: mail
```

For standalone runs, set `LDAP_URL` (LDAPS), `LDAP_BIND_DN`, `LDAP_BIND_PASSWORD`, `LDAP_BASE_DN`, `LDAP_USER_FILTER` and `LDAP_NAME_ATTR`. The user filter must contain `{group}`. GS escapes each substituted group value. Set `LDAP_EMAIL_ATTR` to an administrator-controlled attribute (default `mail`).

## Account matching

Run one directory sync per organization. GS trims and case-folds email addresses, encrypts the normalized address in `people.email` and keys each person by `ldap_uid(org, email)`. The display name falls back to the normalized address. User DNs link search results only during the current scan.

Each eligible entry must have one valid email address that appears exactly once among distinct entries returned for configured groups. GS excludes missing, malformed, multivalued and duplicate addresses before publishing group memberships. An address on a multivalued entry also blocks a match on another entry. A successful scan expires previously published people who no longer qualify.

A changed normalized email creates a new identity. GS never transfers bindings to the new address. Reassigning an old address can give someone else the same identity, including its existing permissions. Do not recycle addresses. Restrict email and group assignment to trusted administrators. Self-assigned addresses can enable impersonation and self-assigned groups can grant administrative access.

## Configured group membership

GS reads the organization’s cohorts from MongoDB and queries each distinct concrete ID in their `group_ids` lists once. GS publishes all observed memberships. For LDAP onboarding, BE selects the lowest numeric priority among cohorts matching an observed group ID.

Default (`null`) supports walk-in onboarding and explicitly assigned Default skills. Adding Default alone sends no welcome. Default triggers no LDAP membership search, takes no part in LDAP cohort selection and grants no group membership.

GS skips addresses ending in `@telegram.jarvis.invalid` before deriving LDAP user IDs. These internal Telegram addresses cannot establish directory membership. GS still publishes the group catalog and other eligible members.

For each group it escapes the exact configured ID as an LDAP filter value, substitutes it for `{group}` in `LDAP_USER_FILTER` and searches under `LDAP_BASE_DN`. The filter must restrict results to members of that group. Put any account exclusions in the same filter. GS trusts the email attribute on the returned user object and performs no separate user lookup. A person returned by multiple groups receives the combined memberships.

When a configured group includes a walk-in with the same organization and normalized email, GS updates that person in place, preserving activity and account bindings. Only GS-managed records expire when people leave all configured groups.

## Group discovery

Every scan pages through group entries, even with no cohorts or only Default selections. GS requests only ID and name attributes and publishes the catalog to MongoDB in `discovered_groups`, keyed by `digest(org, group_id)`. BE reads fresh suggestions from MongoDB. Administrators can enter an ID before discovery. Discovery does not limit membership searches or trigger onboarding. Every configured group participates in automatic onboarding.

| Variable | Default |
| --- | --- |
| LDAP_GROUP_BASE_DN | `LDAP_BASE_DN`. Set a separate group base if the user subtree excludes groups. |
| LDAP_GROUP_FILTER | `(\|(objectClass=group)(objectClass=groupOfNames)(objectClass=groupOfUniqueNames)(objectClass=posixGroup))` |
| LDAP_GROUP_ID_ATTR | `dn` uses the entry DN. Otherwise choose a unique single-valued string attribute matching the membership filter. |
| LDAP_GROUP_NAME_ATTR | `cn`. A missing or blank name falls back to the ID. |

Keep the discovery filter restricted to group objects. Missing or duplicate IDs, ambiguous attributes, incomplete searches and changes to cohort IDs, priorities or group selections during the scan abort publication. A successful publication removes obsolete catalog entries, expires people outside configured memberships and revokes their onboarding verification. BE owns enrollment and invitation scheduling.

## Account deletion and rediscovery

GS sets `discovered_at` to the UTC publication time when it inserts a person. Refreshes and walk-in promotions leave that field unchanged. Rediscovery after deletion creates a fresh timestamp.

Jarvis deletes the account synchronously without changing LDAP or LibreChat. If the person still belongs to a configured LDAP group, GS discovers them again on the next sync and they are eligible for fresh onboarding.

## Local Compose scheduling

Use the `development` target locally as `jarvis-gs:development`. Mount `gs` at `/app/gs` and `common/src` at `/app/common/src`, both read-only. The development entrypoint watches both trees for Python edits and restarts `python -m gs.loop`. Rebuild when dependencies, the Dockerfile or the copied entrypoint change.

The default `production` target copies the sync code and installs common at build time. Deploy the release version pinned in Helm. The published image has no source mounts, watcher or local loop.

The local loop runs immediately and waits `GS_INTERVAL` seconds (default 30) after each scan, including failed attempts. Use one replica. Logs show a member count after each successful publication.

With `groupOfNames`, configure the directory to maintain the reverse `memberOf` attribute on user entries. With `LDAP_GROUP_ID_ATTR=cn` and CNs safe for direct DN substitution, `(&(objectClass=inetOrgPerson)(memberOf=cn={group},ou=groups,dc=example,dc=test))` matches the cohort group ID `/engineering` to the group whose CN is `/engineering`.
