# Jibre

Jibre issues native LibreChat access tokens to the trusted Jarvis backend and
onboarding worker. Keep port 8000 private and use encrypted transport between
hosts. Anyone with the service secret can request a bearer for an eligible
owner. Keep request bodies, authorization headers and responses out of logs.

## Configuration

Build from the repository root with `docker build --build-context common=./common -t jibre ./jibre`.
The common package supplies email normalization. For local Python development,
install with `python -m pip install -r jibre/requirements.txt ./common`.

- Set `JIBRE_TOKEN` to an independent random service secret of at least 32 bytes.
- Set `JWT_SECRET` to the same strong HS256 signing secret used by stock
  LibreChat v0.8.9. Share it only between LibreChat and Jibre. Keep refresh
  and encryption secrets exclusively in LibreChat. Synchronize both clocks.
- Set `MONGO_URI` to the LibreChat database URI including the database name.
  Use one trusted OIDC issuer and the default tenant per database. Grant
  Jibre find, insert and listIndexes on users. Jibre never updates an existing
  account. Restrict service access to authorized callers because a request
  can create an account before the first interactive sign-in.

## LibreChat user indexes

Store every users.email trimmed and casefolded. Stock v0.8.9 supplies a
unique ascending (email, tenantId) index and an ascending OpenID index
starting with openidId, partial on its existence. A unique email index and
a standalone openidId index also work. Use visible simple-collation indexes
with full email coverage. Restart Jibre after index changes. Jibre checks
indexes on first use, hints each lookup and reads at most two matches.
It fails closed without the required indexes and creates none itself.

Exact equality cannot find mixed-case, padded or otherwise noncanonical
addresses or detect them as duplicates. Ensure all writers use the same
normalization before enabling this integration.

## Token contract

The only route is `POST /v1/token`. Send `Authorization: Bearer <JIBRE_TOKEN>`
without cookies and a JSON body containing only `{"email":"user@example.org"}`.
The response contains `access_token`, `expires_in` (60) and `owner_id` (the
LibreChat ObjectId string). The reusable HS256 JWT carries that ID as `id`,
the issuance time in seconds as `iat` and milliseconds as `issuedAtMs`, and
`exp = iat + 60`. Rotating the service secret does not invalidate issued JWTs.

On an indexed email miss Jibre inserts a passwordless OpenID USER with
emailVerified false and no subject or issuer. A competing insert triggers
a fresh lookup of the winner. Only Jibre-created accounts marked
`jibreProvisioned: true` can receive tokens before binding. LibreChat's
[stock OpenID email fallback](https://github.com/danny-avila/LibreChat/blob/v0.8.9/packages/api/src/auth/openid.ts)
binds the actual subject and issuer on first login using the same email.
Once a subject exists Jibre checks that its unique OpenID binding still
matches the owner and tenant. It rejects banned, disabled
and expired accounts. The caller authorizes each operation and compares
`owner_id` with the expected pinned owner before using the bearer directly
against LibreChat's native APIs. Reject mismatches and never transfer a
binding based on the response. The bearer has the owner's native permissions
until expiry, subject to LibreChat's own access checks.

Errors include 401 for service authentication, 403 for inactive accounts,
409 for ambiguous owners or invalid bindings, 422 for invalid
input and 503 for database or index failures.
