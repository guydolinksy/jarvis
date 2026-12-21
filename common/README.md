# Shared MongoDB contracts

Install the local Python distribution `jarvis-common` from this directory.
It requires Python 3.11+ and PyMongo 4. BE and Jibre receive this directory
as the named Docker build context `common`. GS builds with the repository
root as context and copies `common/`. Include pyproject.toml and the entire
src tree in each case. There is no common service or image.

## Storage

Use `jarvis_common.mongo.JarvisDatabase` to type a consumer's existing
database handle. Its attributes map each collection name to the document
type used for full reads and inserts. Jibre stores only its own grant model
in the LibreChat database. Native LibreChat collections remain external.

TypedDict constructors produce ordinary dictionaries without runtime
validation. Use the consumer's API validation before constructing documents.
Projections return only the requested fields. Keep updates atomic and omit
immutable identifiers from $set. Absent fields and explicit nulls differ.
For example, an absent pending_invitation excludes an enrollment from the
partial index. Preserve BSON dates, opaque bytes, and ISO strings as declared.

## Directory synchronization

BE and GS own separate clients. Both use the `jarvis` database and the same
organization, normalized OIDC issuer and encryption key. Derive a person's
_id with `jarvis_common.codec.digest(org, issuer, subject)`. Use
`encrypt(cipher, value)` and `decrypt(cipher, value)` with the consumer's
Fernet instance. A Person stores encrypted subject, label, groups and
optional authoritative directory email. Keep source, expires and last_activity_at
in their queryable forms. GS reads Group presets and tracks directory
membership and expiry. BE owns enrollment and invitation processing.

## Connector identity

Slack, Mattermost and Jabber each resolve incoming senders, group members
and outbound recipients within their own platform instance. A proactive
invitation can precede a first login, direct chat or LibreChat account.
Store encrypted email for proactive invitations and encrypted recipient
for explicit native sends. A connector must reject
ambiguous or unverified matches. An invitation grants no inbound access.

ChannelRoute stores the connector's encrypted identities snapshot and
its BSON datetime expiry in identities_until. Require a fresh snapshot
for inbound routing, scoped to service instance, account and revision.
Only the connector resolves a directory email to a native member ID.

Older documents may contain ims and since in people or onboarding,
memberships.identities or channel_routes.claim. Ignore these fields for
identity resolution. The shared models perform no database migration.

## Permanent deletion

Use `user_deletions` with the existing scoped user digest as `_id`.
Both `pending` and `deleted` block recreation. Check the marker inside
each directory publication transaction, including retries. Coordinate
concurrent writes with the backend's removal of the person in the same
transaction as creation of the marker. A snapshot read alone does not
serialize competing writes to different documents.

While cleanup is pending, the backend can retain encrypted subject and
the Chat owner ID to retry scoped cleanup. Unset both on completion.
Keep the scoped marker and creation date without a TTL. The default
unique MongoDB index on `_id` supports these lookups. Mining page receipts
can carry `uid` for cleanup. Older receipts may lack this field, so absence
alone does not establish ownership. Scrapers can also carry an optional
`uid`. During asynchronous cleanup, `retry_at` schedules another attempt
and `chat_done` tracks Chat cleanup. A record's `purging` list identifies
users awaiting search index refresh. It never grants access. All four
fields can be absent on older documents.

## Index ownership

Call the functions in `jarvis_common.indexes` at the original consumer
startup points. BE uses api_indexes, credential_indexes when Jibre is
configured, onboarding_indexes and ingestion_indexes. Jibre passes its
majority-write grant collection to grant_indexes. GS needs no index setup.
Importing the package performs no database operations.
