# Group synchronization

Set `gs.enabled: true` in the parent Jarvis chart to enable the CronJob.
The job uses the default command of `gs.image` and connects directly to the
Jarvis MongoDB database. Mirror `jarvis-gs` alongside the other release images
for offline sites. Set `global.imagePrefix` or override `gs.image.prefix`.

Example parent values for Keycloak

```yaml
gs:
  enabled: true
  provider: keycloak
  orgId: "default"
  databaseSecret: jarvis-gs-db
  directorySecret: jarvis-gs
  keycloak:
    url: https://identity.example.org
    realm: staff
    clientId: jarvis-directory
```

Create the following Secrets in the release namespace. Only the indicated keys
are consumed.

- `gs.databaseSecret` supplies `MONGO_URL` with dedicated database credentials
  and `ENCRYPTION_KEY` matching Jarvis. Match the API database and organization.
- `global.librechat.existingSecretName` supplies `OIDC_ISSUER` via
  `oidc.issuerKey`. Use the same issuer and immutable subjects as sign-in.
- `gs.directorySecret` supplies `KC_CLIENT_SECRET` for Keycloak or
  `LDAP_BIND_DN` and `LDAP_BIND_PASSWORD` for LDAP.
- Optional `gs.caSecret` supplies only `ca.crt` for directory TLS.

For LDAP set `gs.provider: ldap`, `gs.ldap.url` to an LDAPS URL and
`gs.ldap.baseDN` to the user search base. Keep the `{group}` placeholder in
`userFilter`. Configure `subjectAttribute`, `nameAttribute` and, for Dex,
`dexConnectorId` under `gs.ldap`. Use `gs.groupMap` to map monitored groups
to directory identifiers. Match the LDAP subject attribute to Dex's
`userSearch.idAttr` (for example, `uid`). Use a trusted directory for
verified mail. Remove legacy platform mappings from site overlays.

GS discovers people and refreshes group membership. Slack, Jabber and
Mattermost each resolve incoming senders and proactive invitation recipients
within their own instance. Invitations require no previous conversation or
LibreChat account. Ambiguous or unverified matches must be rejected.
Allow each enabled connector to reach its platform lookup endpoints through
`network.httpsTo` or `network.egressByComponent`. Keep platform credentials
out of the GS directory Secret.

The default schedule runs every five minutes without overlap. Set
`gs.ttlSeconds` (GS_TTL, default 900) longer than the refresh interval
plus expected runtime. Only the API and onboarding receive GS_ENABLED.
They consume fresh people records from source `gs` and handle enrollment
and invitations.

With chart network policies enabled, GS has no ingress. Default egress allows
DNS, MongoDB and either Keycloak HTTPS or LDAPS. Restrict destinations with
`gs.mongoTo` and `gs.directoryTo` NetworkPolicy peer lists. Empty lists
allow any destination on those ports. To use custom rules replace the full
list with `network.egressByComponent.gs`, including DNS. Shared
`network.additionalEgress` does not apply to GS.
