"""BSON shapes for full reads. Keep projections and atomic updates partial.

TypedDict constructors return plain dictionaries. Ciphertext marks bytes already
encrypted by the caller. No conversion, defaults or connection setup takes place.
"""

from datetime import datetime
from typing import Literal, NotRequired, Protocol, TypedDict

from bson import ObjectId
from pymongo.collection import Collection

Ciphertext = bytes


class Document(TypedDict):
    _id: str


class Scoped(Document):
    org: str
    issuer: str


class Generation(TypedDict):
    id: str
    started: datetime


class User(Document):
    org_id: str
    profile: NotRequired[Ciphertext]
    litellm: NotRequired[Ciphertext]
    litellm_revision: NotRequired[str]
    litellm_revoked: NotRequired[bool]
    generating: NotRequired[Generation]


class Login(Document):
    nonce: str
    platform: str | None
    verifier: Ciphertext
    revision: str
    expires: datetime


class Session(Document):
    user: str
    org: str
    administrator: bool
    revision: str
    expires: datetime


class Membership(Scoped):
    revision: str
    verified_at: str
    administrator: bool
    expires: datetime


class UserDeletion(Scoped):
    """Both states block recreation. Drop subject and owner after cleanup."""

    status: Literal["pending", "deleted"]
    created: datetime
    subject: NotRequired[Ciphertext]
    owner: NotRequired[str]
    retry_at: NotRequired[datetime]
    chat_done: NotRequired[bool]


class Person(Scoped):
    """Directory observation keyed by digest(org, issuer, subject)."""

    subject: Ciphertext
    label: Ciphertext
    source: str
    expires: datetime
    groups: Ciphertext
    email: NotRequired[Ciphertext | None]
    last_activity_at: NotRequired[datetime]


class DiscoveredGroup(Scoped):
    group_id: str
    name: str
    seen: datetime


class Group(TypedDict):
    # Replacement upserts use the compound key and let Mongo assign _id.
    _id: NotRequired[ObjectId]
    org: str
    issuer: str
    group_id: str
    enabled: bool
    priority: NotRequired[int]
    prompt: Ciphertext
    platforms: list[str]


class Enrollment(Scoped):
    prompt: Ciphertext
    suggestions: NotRequired[list[str]]
    pending_invitation: NotRequired[list[str]]


class Onboarding(Scoped):
    uid: str
    owner: str
    prompt: Ciphertext
    subject: NotRequired[Ciphertext]
    sync_pending: NotRequired[bool]
    verified_until: NotRequired[datetime]
    url: str


class Invitation(Document):
    """A proactive invitation may precede a login or conversation binding."""

    service: str
    created: datetime
    expires: datetime
    state: str
    email: NotRequired[Ciphertext]
    recipient: NotRequired[Ciphertext]
    body: NotRequired[Ciphertext]
    revision: NotRequired[str]
    epoch: NotRequired[str]
    configuration: NotRequired[str]
    uid: NotRequired[str]
    org: NotRequired[str]
    issuer: NotRequired[str]


class CredentialSync(Document):
    org: str
    due: datetime
    request: str
    status: str
    attempts: int
    lease: NotRequired[str]
    until: NotRequired[datetime]
    confirmed_until: NotRequired[datetime]
    target: NotRequired[Ciphertext]
    managed: NotRequired[bool]
    applied: NotRequired[str | None]


class UserPrompt(Document):
    org: str
    prompt: Ciphertext


class Resource(Scoped):
    groups: list[str]
    enabled: bool
    content: Ciphertext


class ResourceCopy(Scoped):
    owner: str
    content: Ciphertext


class Analytics(Document, total=False):
    accepted: int
    duplicates: int
    searches: int


class Alfred(Document):
    org: str
    token_hash: str


class Receipt(Document):
    hash: str


class Page(Receipt):
    """Mining page deduplication receipt."""

    uid: NotRequired[str]


class Record(Document):
    org: str
    version: int
    users: list[str]
    purging: NotRequired[list[str]]
    body: Ciphertext
    pending: bool
    due: NotRequired[datetime]
    lease: NotRequired[str]


class Scraper(Document):
    uid: NotRequired[str]
    binding: str
    due: datetime | None
    lease: NotRequired[str]
    refresh: NotRequired[Ciphertext]
    checkpoint: NotRequired[Ciphertext]
    pending: NotRequired[Ciphertext | None]
    version: NotRequired[int]
    blocked: NotRequired[int]


class Mining(Document):
    org: str
    uid: str
    platform: str
    config: Ciphertext
    credentials: Ciphertext
    checkpoint: Ciphertext
    status: str
    job_id: str | None
    lease: str | None
    due: NotRequired[datetime]
    attempts: NotRequired[int]


class ChannelService(Document):
    settings: Ciphertext


class Cursor(Document):
    cursor_hash: str
    cursor: NotRequired[Ciphertext | None]


class ChannelRoute(Cursor):
    org: str
    identities: NotRequired[Ciphertext]
    identities_until: NotRequired[datetime]
    policy: Ciphertext
    revision: str
    since: str
    routes: Ciphertext
    private_pairs_since: NotRequired[str]


class DMOffset(Cursor):
    epoch: str


class DMChannel(Document):
    sender: str
    epoch: str
    channel_type: str
    cid: str
    target: Ciphertext
    awaiting_first: NotRequired[bool]


class DMSequence(Document):
    seq: int


class InvitedRoom(Cursor):
    scope: str
    activation: str
    since: str
    info: Ciphertext
    members: str
    joined: bool
    expires: datetime
    sequence: NotRequired[int]


class ChatPolicy(Document):
    org: str
    policy: str


class ChatChoice(Document):
    uid: str
    org: str
    room: str
    changed: datetime
    active: bool
    present: bool
    joined: datetime
    version: str
    epoch: str
    peer: Ciphertext
    created_cid: NotRequired[str]


class GroupEvent(Document):
    remaining: int
    payload: NotRequired[Ciphertext]


class ChannelInbox(Document):
    org: str
    platform: str
    channel: str
    epoch: str
    cid: str
    sequence: int
    created: datetime
    due: datetime
    pending: bool
    first: NotRequired[bool]
    payload: NotRequired[Ciphertext]
    choice: NotRequired[str]
    version: NotRequired[str]
    event: NotRequired[str]
    lease: NotRequired[str]
    turn_parent: NotRequired[str]
    submitted_at: NotRequired[datetime]
    turn_hash: NotRequired[str]
    delivered: NotRequired[datetime]
    revoked: NotRequired[bool]
    held: NotRequired[bool]


class JibreGrant(Document):
    owner_id: str
    subject: str
    purpose: Literal["keys", "chat"]
    tenantId: ObjectId | str | None
    issuedAt: datetime
    expiresAt: datetime


class JarvisDatabase(Protocol):
    user_deletions: Collection[UserDeletion]
    users: Collection[User]
    logins: Collection[Login]
    sessions: Collection[Session]
    memberships: Collection[Membership]
    people: Collection[Person]
    discovered_groups: Collection[DiscoveredGroup]
    groups: Collection[Group]
    enrollments: Collection[Enrollment]
    onboarding: Collection[Onboarding]
    onboarding_outbox: Collection[Invitation]
    credential_sync: Collection[CredentialSync]
    user_prompts: Collection[UserPrompt]
    resource_catalog: Collection[Resource]
    resource_copies: Collection[ResourceCopy]
    analytics: Collection[Analytics]
    alfred: Collection[Alfred]
    receipts: Collection[Receipt]
    pages: Collection[Page]
    records: Collection[Record]
    scrapers: Collection[Scraper]
    mining: Collection[Mining]
    channel_services: Collection[ChannelService]
    channel_routes: Collection[ChannelRoute]
    dm_offsets: Collection[DMOffset]
    dm_channels: Collection[DMChannel]
    dm_sequences: Collection[DMSequence]
    invited_rooms: Collection[InvitedRoom]
    chat_policies: Collection[ChatPolicy]
    chat_choices: Collection[ChatChoice]
    group_events: Collection[GroupEvent]
    channel_inbox: Collection[ChannelInbox]


class JibreDatabase(Protocol):
    jibre_grants: Collection[JibreGrant]
