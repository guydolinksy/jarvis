"""Existing indexes by consumer startup phase. No import-time database access."""

from .mongo import JarvisDatabase


def api_indexes(db: JarvisDatabase) -> None:
    db.channel_services.create_index(
        [('org', 1), ('platform', 1), ('identity', 1)],
        unique=True, partialFilterExpression={'identity': {'$exists': True}},
    )
    db.channel_services.create_index([('org', 1), ('platform', 1)])
    db.channel_inbox.create_index('config_id')
    db.dm_channels.create_index('config_id')
    db.group_events.create_index('config_id')
    db.invited_rooms.create_index('config_id')
    db.resource_catalog.create_index([('org', 1), ('issuer', 1), ('enabled', 1), ('groups', 1)])
    db.resource_catalog.create_index([('org', 1), ('issuer', 1), ('kind', 1), ('groups', 1)])
    db.resource_copies.create_index([('org', 1), ('issuer', 1), ('owner', 1)])
    db.invited_rooms.create_index([('scope', 1), ('joined', 1)])
    db.chat_choices.create_index([('room', 1), ('present', 1), ('active', 1)])
    db.chat_choices.create_index([('org', 1), ('uid', 1), ('present', 1)])
    db.alfred.create_index('token_hash', unique=True)
    db.mining.create_index([('org', 1), ('platform', 1), ('status', 1), ('due', 1)])
    db.memberships.create_index('expires', expireAfterSeconds=0)
    db.sessions.create_index('expires', expireAfterSeconds=0)
    db.logins.create_index('expires', expireAfterSeconds=0)
    db.onboarding_outbox.create_index([('service', 1), ('state', 1), ('created', 1)])
    db.enrollments.create_index([('org', 1)],
                                partialFilterExpression={'pending_invitation': {'$exists': True}},
                                name='pending_invitations_by_org')


def credential_indexes(db: JarvisDatabase) -> None:
    db.credential_sync.create_index([('org', 1), ('due', 1)])
    db.onboarding.create_index([('org', 1), ('sync_pending', 1)])


def onboarding_indexes(db: JarvisDatabase) -> None:
    db.enrollments.create_index([('org', 1), ('_id', 1)])
    db.people.create_index([('org', 1), ('source', 1), ('expires', 1)])
    db.cohorts.create_index([('org', 1), ('priority', 1)])
    db.onboarding.create_index([('org', 1), ('owner', 1)])
    db.channel_inbox.create_index([('org', 1), ('pending', 1), ('cid', 1), ('sequence', 1)])


def ingestion_indexes(db: JarvisDatabase) -> None:
    db.records.create_index([('org', 1), ('pending', 1), ('due', 1)])
