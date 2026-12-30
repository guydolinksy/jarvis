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


class AlfredPairing(TypedDict):
    code_hash: str
    expires: datetime  # Check at redemption. No TTL on users.


class User(Document):
    org_id: str
    alfred_pairing: NotRequired[AlfredPairing]
    contact_sequence: NotRequired[int]  # Orders private contacts including Ask requests.
    restrictions_revision: NotRequired[int]  # Created on first save.
    schedule_scope_revision: NotRequired[int]  # Serializes schedule approvals with user deletion.
    telegram_link_version: NotRequired[int]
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
    """Key domain users by ldap_uid and standalone Telegram users by telegram_uid."""

    email: NotRequired[Ciphertext | None]  # Absent or null for standalone Telegram users.
    telegram_peer: NotRequired[Ciphertext]
    label: Ciphertext
    source: Literal["gs", "walk_in", "telegram"]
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
    """None selects walk-in enrollment and can supply a Default skill priority."""

    group_ids: list[str | None]
    priority: int
    prompt: Ciphertext
    platforms: list[str]
    onboarding_message: Ciphertext


class PendingInvitation(TypedDict):
    onboarding_message: Ciphertext


class Enrollment(OrganizationDocument):
    enrolled_at: datetime  # UTC start of this enrollment.
    default_walk_in: NotRequired[bool]
    prompt: Ciphertext
    suggestions: NotRequired[list[str]]  # Separate LibreChat greeting only.
    pending_invitation: NotRequired[PendingInvitation]
    pending_skills: NotRequired[list[str]]  # Catalog IDs only.
    skills_due: NotRequired[datetime]
    skills_revision: NotRequired[str]


class Onboarding(OrganizationDocument):
    uid: str
    owner: str
    prompt: Ciphertext
    expired_records_through: NotRequired[datetime]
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
    contact: NotRequired[bool]
    lease: NotRequired[str]  # Digest of the SMTP worker lease for a granted send.
    email: NotRequired[Ciphertext]
    recipient: NotRequired[Ciphertext]
    body: NotRequired[Ciphertext]  # InvitationBody or a string for explicit native sends.
    revision: NotRequired[str]
    epoch: NotRequired[str]
    configuration: NotRequired[str]
    uid: NotRequired[str]
    org: NotRequired[str]


class MCPCredential(OrganizationDocument):
    """Key by Jarvis UID. Never store the raw personal token."""

    owner: str  # LibreChat owner ID, 24 hexadecimal characters.
    digest: str  # SHA-256 hex digest of the ASCII token.
    active: bool


class PrivateSchedule(OrganizationDocument):
    """Approval for one owner's exact native LibreChat schedule definition."""

    uid: str
    owner: str
    schedule_id: str
    definition_hash: str
    revision: int
    approved_at: datetime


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


RestrictionDecision = Literal["drop", "ask", "allow"]
RestrictionPlatform = Literal["jabber", "slack", "mattermost", "teams", "telegram", "email", "graph"]


class _SenderDecisions(TypedDict):
    me: RestrictionDecision
    assistant: RestrictionDecision
    trusted_private_only: NotRequired[bool]  # BE defaults an omitted flag to False.


class CategoryRestriction(_SenderDecisions):
    scope: Literal["category"]
    name: str
    description: str


class ConnectionRestriction(_SenderDecisions):
    scope: Literal["connection"]
    platform: RestrictionPlatform
    connection: str


class ChannelRestriction(_SenderDecisions):
    scope: Literal["channel"]
    platform: RestrictionPlatform
    connection: str
    channel: str


RestrictionRule = CategoryRestriction | ConnectionRestriction | ChannelRestriction


class Restrictions(OrganizationDocument):
    """Key by owner UID. Encrypt the entire list of 0–200 RestrictionRule rows."""

    rules: Ciphertext


ResourceKind = Literal["skill", "agent", "prompt_template"]


class SkillGroup(TypedDict):
    """Default option, push and always compete at every onboarding. A winning pull suppresses them."""

    group_id: str | None  # None selects Default.
    mode: Literal["pull", "option", "push", "always"]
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
    groups: list[str | None]  # A null entry alone never grants access.
    enabled: NotRequired[bool]  # Required for agents and prompt templates only.
    content: Ciphertext


class ResourceCopy(Scoped):
    """Personal agent or prompt template. LibreChat owns personal skills."""

    owner: str
    content: Ciphertext


class Analytics(Document, total=False):
    accepted: int
    duplicates: int
    searches: int
    record_clock: datetime


class Alfred(Document):
    """Jabber uses the UID as _id. Outlook uses digest(org, uid, "outlook")."""

    org: str
    token_hash: str
    grant_epoch: NotRequired[str]
    uid: NotRequired[str]
    platform: NotRequired[Literal["outlook"]]


class _AlfredDevice(OrganizationDocument):
    name: str
    token_hash: str


class PendingAlfredDevice(_AlfredDevice):
    state_hash: str
    expires: datetime


class ActiveAlfredDevice(_AlfredDevice):
    uid: str
    created_at: datetime
    # Both absent until the first rotation of a legacy credential.
    renew_after: NotRequired[datetime]
    credential_expires_at: NotRequired[datetime]
    retired_token_hashes: NotRequired[list[str]]


AlfredDevice = PendingAlfredDevice | ActiveAlfredDevice


class Page(Document):
    """Mining page deduplication receipt."""

    hash: str
    uid: NotRequired[str]


class GraphOAuth(OrganizationDocument):
    """Short-lived Graph authorization bound to the initiating user and session."""

    uid: str
    config_id: str
    session: str
    state: Ciphertext
    expires: datetime


class Scraper(Document):
    org: NotRequired[str]
    uid: NotRequired[str]  # Personal grants only.
    config_id: NotRequired[str]
    source_id: NotRequired[str]
    mailbox: NotRequired[Ciphertext]
    account: NotRequired[str]  # Microsoft account digest.
    allow_send: NotRequired[bool]
    ready: NotRequired[bool]
    service: NotRequired[bool]
    binding: str
    due: datetime | None
    next_sync_from: NotRequired[datetime]  # Base time for recurring sync only.
    lease: NotRequired[str]
    refresh: NotRequired[Ciphertext]
    checkpoint: NotRequired[Ciphertext]
    blocked: NotRequired[int]


class Mining(Document):
    org: str
    uid: str
    platform: str
    grant_epoch: NotRequired[str]
    config_id: str  # Explicitly selected Slack, Mattermost or email service.
    continuous: NotRequired[bool]
    config: Ciphertext
    credentials: Ciphertext
    checkpoint: Ciphertext
    status: str
    job_id: str | None
    lease: str | None
    due: NotRequired[datetime]
    next_sync_from: NotRequired[datetime]  # Base time for recurring sync only.
    attempts: NotRequired[int]


class ChannelService(OrganizationDocument):
    """Shared fields. Full stored documents require a platform and its intervals."""

    identity: str
    name: NotRequired[str]  # Display only. Duplicate names are allowed.
    settings: Ciphertext  # Includes pending_edit until BE applies the new configuration.
    credential_id: NotRequired[str]


class PollingService(ChannelService):
    platform: Literal["teams", "jabber", "telegram"]
    poll_interval_seconds: int  # 1–120, limited to 1–20 for Telegram.


class PollingAndSyncService(ChannelService):
    platform: Literal["slack", "mattermost"]
    poll_interval_seconds: int  # 1–120
    sync_interval_seconds: int  # 1–86400


class InboxCheckpoint(TypedDict):
    uidvalidity: int
    last_uid: int


class CheckedInbox(TypedDict):
    checked: datetime
    checkpoint: InboxCheckpoint


class InboxLease(TypedDict):
    lease: str  # Digest of the worker lease.
    until: datetime


class LeasedCheckedInbox(CheckedInbox, InboxLease):
    pass


class EmailService(ChannelService):
    platform: Literal["email"]
    poll_interval_seconds: int  # 1–120 for the service inbox.
    sync_interval_seconds: int  # 1–86400 for personal imports.
    inbox: NotRequired[InboxLease | CheckedInbox | LeasedCheckedInbox]


class GraphService(ChannelService):
    platform: Literal["graph"]
    sync_interval_seconds: int  # 1–86400


StoredChannelService = PollingService | PollingAndSyncService | EmailService | GraphService


class SlackServiceCredentials(TypedDict):
    """Required worker references. BE derives the app ID from the stored bot ID."""

    credential_id: str  # Bot token.
    app_credential_id: str  # Socket Mode app token with connections:write.


class ConnectorCredential(Document):
    """BE adds expires_at before publishing. Only owner grants carry uid and require org."""

    ciphertext: Ciphertext
    org: NotRequired[str]
    uid: NotRequired[str]
    expires_at: NotRequired[datetime]


class PersonalSendCredential(TypedDict):
    """Encrypted JSON inside a short-lived connector credential."""

    user_id: str
    config_id: str
    channel: str
    allow_send: bool
    config: dict[str, object]
    credentials: dict[str, object]


class WorkerClaimCredential(TypedDict):
    """Encrypted JSON for one mining or outbound worker job."""

    job_id: str
    credentials: dict[str, object]


class PersonalEmailConfig(TypedDict):
    """Owner settings. Service endpoints come from the selected admin configuration."""

    config_id: str
    allow_send: bool
    smtp_inherit: bool


class PersonalEmailCredentials(TypedDict, total=False):
    """Omitted passwords may be retained on an unchanged binding."""

    password: str
    smtp_password: str


class TelegramLink(OrganizationDocument):
    """Pending account link keyed by nonce digest, awaiting signed-in confirmation."""

    config_id: str
    uid: str
    account: str  # Bot ID digest.
    email: Ciphertext
    expires: datetime
    claim_id: NotRequired[str]
    peer: NotRequired[Ciphertext]
    code_hash: NotRequired[str]
    attempts: NotRequired[int]


class TelegramKeyboard(OrganizationDocument):
    """Key by random keyboard ID digest. Only a bound welcome can accept clicks."""

    config_id: str
    uid: str
    account: str  # Bot and activation digest.
    peer: str  # Telegram user ID digest.
    buttons: Ciphertext  # Ordered remaining skill names and opaque tokens.
    expires: datetime
    version: int
    message_id: NotRequired[str]  # Final welcome message ID digest after sending.


class OnboardingActions(OrganizationDocument):
    """One invitation job, keyed by job ID. BE owns the encrypted action list."""

    uid: str
    config_id: str
    platform: Literal["slack", "teams", "jabber", "email"]
    configuration: str
    expires: datetime
    actions: Ciphertext
    version: int
    peer: NotRequired[Ciphertext]
    channel: NotRequired[Ciphertext]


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


class _AskDestination(TypedDict):
    id: str
    config_id: str
    activation: str
    primary_version: str


class QueuedAskJob(_AskDestination):
    state: Literal["queued"]


class ClaimedAskJob(_AskDestination):
    state: Literal["claimed"]
    revision: str
    until: datetime


class _AskReceipt(OrganizationDocument):
    """Delivery deduplication for one proposal. Grants no authority to send."""

    private_uid: str
    pending: Literal[False]


class QueuedAskReceipt(_AskReceipt):
    ask_status: Literal["queued"]
    ask_until: datetime
    contact_sequence: int
    private_ready: datetime
    private_jobs: list[QueuedAskJob | ClaimedAskJob]  # Exactly one primary DM.
    private_body: Ciphertext


class FinishedAskReceipt(_AskReceipt):
    ask_status: Literal["delivered", "drop", "uncertain"]


AskReceipt = QueuedAskReceipt | FinishedAskReceipt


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
    turn_uid: NotRequired[str]
    turn_owner: NotRequired[str]
    turn_message_id: NotRequired[str]
    turn_primary_version: NotRequired[str]
    turn_sender_hash: NotRequired[str]
    turn_activation: NotRequired[str]
    turn_verified_dm: NotRequired[bool]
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
    mcp_credentials: Collection[MCPCredential]
    private_schedules: Collection[PrivateSchedule]
    user_prompts: Collection[UserPrompt]
    restrictions: Collection[Restrictions]
    resource_catalog: Collection[Resource]
    resource_copies: Collection[ResourceCopy]
    analytics: Collection[Analytics]
    alfred: Collection[Alfred]
    alfred_devices: Collection[AlfredDevice]
    pages: Collection[Page]
    graph_oauth: Collection[GraphOAuth]
    scrapers: Collection[Scraper]
    mining: Collection[Mining]
    channel_services: Collection[StoredChannelService]
    connector_credentials: Collection[ConnectorCredential]
    telegram_links: Collection[TelegramLink]
    telegram_keyboards: Collection[TelegramKeyboard]
    onboarding_actions: Collection[OnboardingActions]
    actions: Collection[MattermostAction]
    channel_routes: Collection[ChannelRoute]
    dm_offsets: Collection[DMOffset]
    dm_channels: Collection[DMChannel]
    dm_sequences: Collection[DMSequence]
    invited_rooms: Collection[InvitedRoom]
    chat_policies: Collection[ChatPolicy]
    chat_choices: Collection[ChatChoice]
    group_events: Collection[GroupEvent]
    channel_inbox: Collection[ChannelInbox | AskReceipt]
