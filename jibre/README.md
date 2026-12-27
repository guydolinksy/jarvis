# Jibre

Jibre issues native LibreChat access tokens to the trusted Jarvis backend and
onboarding worker. Jibre does not authenticate callers. Anyone who can reach
port 8000 can request a bearer for an eligible owner. Restrict network access
to those two callers and keep Jibre off public ingress. Use encrypted transport
between hosts. Keep request bodies and responses out of logs.

## Configuration

Build from the repository root with `docker build --build-context common=./common -t jibre ./jibre`.
The common package supplies email normalization. For local Python development,
install with `python -m pip install -r jibre/requirements.txt ./common`.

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

The only route is `POST /v1/token`. Send a JSON body containing only
`{"email":"user@example.org"}`. No service credentials are required.
The response contains `access_token`, `expires_in` (60) and `owner_id` (the
LibreChat ObjectId string). The reusable HS256 JWT carries that ID as `id`,
the issuance time in seconds as `iat` and milliseconds as `issuedAtMs`, and
`exp = iat + 60`. Responses carry `Cache-Control: no-store`.

On an indexed domain email miss Jibre inserts a passwordless OpenID USER with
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

Errors include 403 for inactive accounts,
409 for ambiguous owners or invalid bindings, 422 for invalid
input and 503 for database or index failures.

## Standalone Telegram owners

For a verified standalone Telegram user, the caller sends the result of
`telegram_address(telegram_uid(org, verified_peer))` in the same `email`
field. The local part is exactly 64 lowercase hexadecimal characters followed
by `@telegram.jarvis.invalid`. Whitespace, uppercase and malformed addresses
in this reserved domain return 422. Reserve the entire domain at the identity
provider and in Jarvis. Never accept it as domain sign-in input or use it for
delivery. Only the caller can verify the organization and Telegram peer.

Jibre creates a passwordless USER with provider `jarvis-telegram`,
`jibreProvisioned: true` and the exact UID in `jibreTelegramUid`.
[LibreChat v0.8.9 OpenID email fallback](https://github.com/danny-avila/LibreChat/blob/v0.8.9/packages/api/src/auth/openid.ts#L249-L260)
rejects this provider. Jibre checks the provider, markers, default tenant,
role, unverified email and absence of sign-in bindings and credentials on
every request, including after a competing insert. An incompatible record
returns 409 and stays untouched. The ordinary account status checks and
60-second token contract still apply.

Pin this owner separately from domain owners. After confirmed linking, use
the domain account for future messages. Leave the guest account, history
and credentials in place. Jibre performs no account merge or reassignment.
