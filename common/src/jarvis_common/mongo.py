"""BSON shapes for full reads. Keep projections and atomic updates partial.

TypedDict constructors return plain dictionaries. Ciphertext marks bytes already
encrypted by the caller. No conversion, defaults or connection setup takes place.
"""

from datetime import datetime
from typing import Literal, NotRequired, Protocol, TypedDict

from pymongo.collection import Collection

Ciphertext = bytes


class Document(TypedDict):
    _id: str


class OrganizationDocument(Document):
    org: str


class Scoped(OrganizationDocument):
    issuer: str


class Generation(TypedDict):
    id: str
    started: datetime


class InvitationDelivery(TypedDict):
    """Key by config_id. Destination encrypts the native instance and account."""

    platform: str
    destination: Ciphertext
    job_id: str
    status: Literal["initiated", "success", "failure"]
    updated_at: NotRequired[datetime]


class User(Document):
    org_id: str
    primary_connection: NotRequired[str]
    primary_peer: NotRequired[Ciphertext]
    primary_version: NotRequired[str]
    invitation_delivery: NotRequired[dict[str, InvitationDelivery]]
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


class IdentityBinding(Document):
    """One forward or reverse slot, uniquely keyed by _id."""

    org: str
    uid: str
    key: str
    config_id: NotRequired[str]  # Connector reservations only.


class Person(OrganizationDocument):
    """Key by ldap_uid(org, email). Only expired rows may clear email."""

    email: Ciphertext | None
    label: Ciphertext
    source: Literal["gs", "walk_in"]
    discovered_at: datetime  # UTC start of this person's current lifecycle.
    expires: datetime
    groups: Ciphertext
    activity_since: NotRequired[datetime]  # UTC cutoff advanced only when a repeat is queued.
    last_activity_at: NotRequired[datetime]


class DiscoveredGroup(OrganizationDocument):
    """LDAP group observed by GS, configured or otherwise, keyed by digest(org, group_id)."""

    group_id: str
    name: str
    seen: datetime
    source: Literal["gs"]
    expires: datetime


class WalkInError(Document):
    """Key by organization ID. Missing or blank overrides use DEFAULT_WALK_IN_ERROR."""

    message: Ciphertext


class Cohort(OrganizationDocument):
    """Generated string _id. None matches everyone without conferring membership."""

    group_ids: list[str | None]
    priority: int
    prompt: Ciphertext
    platforms: list[str]
    onboarding_message: Ciphertext


class PendingInvitation(TypedDict):
    onboarding_message: Ciphertext


class Enrollment(OrganizationDocument):
    enrolled_at: datetime  # UTC start of this enrollment.
    prompt: Ciphertext
    suggestions: NotRequired[list[str]]  # Separate LibreChat greeting only.
    pending_invitation: NotRequired[PendingInvitation]


class Onboarding(OrganizationDocument):
    uid: str
    owner: str
    prompt: Ciphertext
    sync_pending: NotRequired[bool]
    verified_until: NotRequired[datetime]
    url: str


class InvitationSkill(TypedDict):
    name: str
    message: str


class InvitationBody(TypedDict):
    """Plaintext shape before encryption for all proactive invitations."""

    text: str
    skills: list[InvitationSkill]


class Invitation(Document):
    """A proactive invitation may precede a login or conversation binding."""

    service: str  # Stable config_id.
    created: datetime
    state: str
    email: NotRequired[Ciphertext]
    recipient: NotRequired[Ciphertext]
    body: NotRequired[Ciphertext]  # InvitationBody or a string for explicit native sends.
    revision: NotRequired[str]
    epoch: NotRequired[str]
    configuration: NotRequired[str]
    uid: NotRequired[str]
    org: NotRequired[str]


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


ResourceKind = Literal["skill", "agent", "prompt_template"]


class SkillGroup(TypedDict):
    group_id: str
    show_in_onboarding: bool
    onboarding_message: str


class ResourceContent(TypedDict):
    """Plaintext shape of Resource.content before encryption."""

    kind: ResourceKind
    name: str
    description: str
    body: str
    skill_groups: NotRequired[list[SkillGroup]]


class Resource(Scoped):
    kind: ResourceKind
    groups: list[str]
    enabled: NotRequired[bool]  # Required for agents and prompt templates only.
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
    config_id: NotRequired[str]  # Pinned Mattermost site for personal import cleanup.
    config: Ciphertext
    credentials: Ciphertext
    checkpoint: Ciphertext
    status: str
    job_id: str | None
    lease: str | None
    due: NotRequired[datetime]
    attempts: NotRequired[int]


class ChannelService(OrganizationDocument):
    """Key by opaque config_id. Identity binds organization, platform, instance and account."""

    platform: str
    identity: str
    name: NotRequired[str]  # Display only. Duplicate names are allowed.
    settings: Ciphertext  # Includes pending_edit until BE applies the new configuration.
    credential_id: NotRequired[str]


class ConnectorCredential(Document):
    ciphertext: Ciphertext


class MattermostAction(Document):
    """Key by token digest. Connectors may extend this type with binding fields."""

    org_id: str
    email: str
    configuration: str  # ChannelService._id
    user_id: str
    channel_id: str
    post_id: str
    skill_name: str
    created_at: datetime


class Cursor(Document):
    cursor_hash: str
    cursor: NotRequired[Ciphertext | None]


class ChannelRoute(Cursor):
    """Shares its config_id with ChannelService via _id."""

    org: str
    platform: str
    identities: NotRequired[Ciphertext]
    identities_until: NotRequired[datetime]
    policy: Ciphertext
    revision: str
    since: str
    routes: Ciphertext
    read_start: NotRequired[str]
    private_pairs_since: NotRequired[str]


class DMOffset(Cursor):
    config_id: str
    read_start: NotRequired[str | None]
    scope: NotRequired[str]
    activation: NotRequired[str]
    channel: NotRequired[Ciphertext]  # Encrypted native Teams channel ID.


class DMVerification(TypedDict):
    uid: str
    activation: str
    state: Literal["dormant"]
    primary_version: NotRequired[str]


class DMChannel(Document):
    config_id: str
    sender: str
    epoch: str
    channel_type: str
    cid: str
    target: Ciphertext
    origin: NotRequired[Ciphertext]
    verification: NotRequired[DMVerification]
    source_scope: NotRequired[str]
    awaiting_first: NotRequired[bool]
    native_cid: NotRequired[str]
    native_scope: NotRequired[str]
    native_empty: NotRequired[bool]


class DMSequence(Document):
    seq: int


class InvitedRoom(Cursor):
    config_id: str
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
    native_cid: NotRequired[str]
    native_scope: NotRequired[str]
    native_empty: NotRequired[bool]


class GroupEvent(Document):
    config_id: str
    remaining: int
    payload: NotRequired[Ciphertext]


class ReplyResult(TypedDict):
    """Connector callback only. BE consumes the reason without storing it."""

    revision: str
    status: Literal["success", "unreachable", "unknown"]
    channel_id: NotRequired[str]  # Existing DM found by legacy verification.
    reason: NotRequired[Literal["chat_not_found"]]  # Definitively missing pinned DM only.


class PrivateReplyJob(TypedDict):
    """Direct claims use the receipt ID. Verification and private sends use distinct IDs."""

    id: str
    config_id: str
    activation: str
    state: Literal["queued", "claimed"]
    primary_version: NotRequired[str]
    revision: NotRequired[str]


class ChannelInbox(Document):
    config_id: str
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
    interactive: NotRequired[bool]  # Never authorizes posting to a group.
    reply: NotRequired[Ciphertext]  # Exact connector turn in the original one-to-one DM.
    reply_ready: NotRequired[datetime]
    private_uid: NotRequired[str]
    private_ready: NotRequired[datetime]
    private_body: NotRequired[Ciphertext]  # Owner, group text or direct sender and optional fallback text, optional pinned_claim.
    private_jobs: NotRequired[list[PrivateReplyJob]]
    payload: NotRequired[Ciphertext]
    choice: NotRequired[str]
    version: NotRequired[str]
    event: NotRequired[str]
    lease: NotRequired[str]
    turn_parent: NotRequired[str]
    native_cid: NotRequired[str]
    deferred_since: NotRequired[datetime]
    submitted_at: NotRequired[datetime]
    turn_hash: NotRequired[str]
    response_id: NotRequired[str]
    delivered: NotRequired[datetime]
    revoked: NotRequired[bool]
    failed: NotRequired[bool]
    failure_reason: NotRequired[str]
    held: NotRequired[bool]  # Legacy receipts only. Fail without replay.


class JarvisDatabase(Protocol):
    identity_bindings: Collection[IdentityBinding]
    users: Collection[User]
    logins: Collection[Login]
    sessions: Collection[Session]
    memberships: Collection[Membership]
    people: Collection[Person]
    discovered_groups: Collection[DiscoveredGroup]
    cohorts: Collection[Cohort]
    walk_in_errors: Collection[WalkInError]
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
    connector_credentials: Collection[ConnectorCredential]
    actions: Collection[MattermostAction]
    channel_routes: Collection[ChannelRoute]
    dm_offsets: Collection[DMOffset]
    dm_channels: Collection[DMChannel]
    dm_sequences: Collection[DMSequence]
    invited_rooms: Collection[InvitedRoom]
    chat_policies: Collection[ChatPolicy]
    chat_choices: Collection[ChatChoice]
    group_events: Collection[GroupEvent]
    channel_inbox: Collection[ChannelInbox]
