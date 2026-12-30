"""Read-only correlation against LibreChat v0.8.9 and Jarvis state."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from uuid import UUID, uuid5, NAMESPACE_URL

from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from redis import Redis
from redis.exceptions import RedisError


chat = MongoClient(os.environ['LIBRECHAT_MONGO_URL'], connect=False, tz_aware=True,
                   retryReads=False, retryWrites=False, timeoutMS=5000).get_default_database()
jobs = Redis.from_url(os.environ['LIBRECHAT_REDIS_URL'], decode_responses=True,
                      socket_connect_timeout=2, socket_timeout=2, protocol=2,
                      lib_name=None, lib_version=None)
# LibreChat's ioredis client appends GLOBAL_PREFIX_SEPARATOR even for an empty prefix.
prefix = os.getenv('LIBRECHAT_REDIS_PREFIX', '') + '::'

# One HMGET so replacement of a stream cannot splice two different generations.
EVENT_FIELDS = ('agentEventDeliveryKey', 'agentEventBindingId', 'agentEventInvocationKey',
                'subagentTaskId', 'recoveredSteerId', 'detachedAgentEventTerminalStatus')
SCHEDULE_FIELDS = ('scheduleId', 'scheduledFor', 'scheduleConfigRevision', 'scheduleManual',
                   'preserveForScheduleReconcile')
FIELDS = ('streamId', 'conversationId', 'userId', 'tenantId', 'status', 'responseMessageId', 'isNewConversation',
          'userMessage', 'mcpRequestBody', 'idempotencyClientRequestId', 'agent_id',
          'isRegenerate', 'compact', 'completedAt', *EVENT_FIELDS, *SCHEDULE_FIELDS)


def turn_id(headers, name):
    value, = headers.getlist(f'x-jarvis-{name}-id')
    if str(UUID(value)) != value:
        raise ValueError('Invalid turn ID')
    return value


def one(collection, query, projection=None):
    matches = list(collection.find(query, projection).limit(2))
    if len(matches) > 1:
        raise ValueError('Ambiguous turn evidence')
    return matches[0] if matches else None


@dataclass(frozen=True)
class TurnEvidence:
    private: bool
    owner_text: str | None = None
    primary: bool = False
    origin_conversation: str | None = None
    origin_message: str | None = None


UNKNOWN = TurnEvidence(private=False)

# Withhold the whole message when quotation boundaries are unclear. Extracting
# fragments risks changing the owner's intent (for example, losing a negation).
QUOTED = re.compile(
    r'(?im)^[ \t]*(?:>|&gt;|(?:-+ *)?(?:forwarded (?:message|from)|original message)|on .+ wrote:)'
    r'|<blockquote\b|\[quote\b|[`"“”«»„「」]|(?<!\w)[\'‘].+?[\'’](?!\w)'
)


def owner_text(user):
    # Only the current job's user message, never the request body, prompt,
    # history, attachments, quoted reply, tool context or assistant response.
    text = user.get('text')
    if (user.get('isCreatedByUser') is not True or not isinstance(text, str) or not text.strip()
            or any(user.get(k) for k in ('quote', 'quotedText', 'quotedMessage', 'forwardedFrom'))
            or QUOTED.search(text)):
        text = None
    return text


def resolve_turn(db, binding, headers, *, include_owner_text=False):
    try:
        cid = turn_id(headers, 'conversation')
        response = turn_id(headers, 'message')
        mid = turn_id(headers, 'parent-message')
        if len({cid, response, mid}) != 3:
            return UNKNOWN
        key = f'{prefix}stream:{{{cid}}}:job'
        job = dict(zip(FIELDS, jobs.hmget(key, FIELDS), strict=True))
        if (job['status'] != 'running' or job['streamId'] != cid or job['conversationId'] != cid
                or job['userId'] != binding['owner'] or job['responseMessageId'] != response
                or job['completedAt'] is not None or job['compact'] not in (None, '0')
                or job['isRegenerate'] not in (None, '0')
                or any(job[field] is not None for field in EVENT_FIELDS)):
            return UNKNOWN
        body = json.loads(job['mcpRequestBody'])
        user = json.loads(job['userMessage'])
        if (not isinstance(body, dict) or not isinstance(user, dict)
                or body['conversationId'] != cid or body['messageId'] != response or body['parentMessageId'] != mid
                or user['conversationId'] != cid or user['messageId'] != mid or 'subagentTriggerProjection' in user):
            return UNKNOWN

        owner = ObjectId(binding['owner'])
        account = chat.users.find_one({'_id': owner}, {'tenantId': 1, 'banned': 1, 'disabled': 1, 'expiresAt': 1})
        now = datetime.now(timezone.utc)
        if (not account or account.get('banned') or account.get('disabled')
                or account.get('tenantId') != job['tenantId']
                or account.get('expiresAt') is not None and account['expiresAt'] <= now):
            return UNKNOWN
        receipt = one(db.channel_inbox, {'org': binding['org'], 'native_cid': cid, 'response_id': response},
                      {k: 1 for k in ('pending', 'interactive', 'event', 'failed', 'turn_verified_dm',
                                      'platform', 'turn_uid', 'turn_owner', 'turn_message_id', 'turn_parent',
                                      'submitted_at', 'due', 'config_id', 'turn_primary_version',
                                      'turn_activation', 'channel', 'cid', 'turn_sender_hash', 'epoch', 'lease')})
        run = one(chat.scheduleruns, {'user': owner, 'tenantId': job['tenantId'], 'conversationId': cid})
        # Origin identifies the live job even when its permissions are PUBLIC.
        # Derive it only after matching the native request and owner above.
        origin = dict(origin_conversation=job['conversationId'], origin_message=user['messageId'])
        if run or any(job[field] is not None for field in SCHEDULE_FIELDS):
            if not run or receipt or not active_run(job, run):
                return UNKNOWN
            return TurnEvidence(private=approved_run(db, binding, job, run), **origin)
        if receipt:
            if not active_receipt(binding, receipt, job, user, now):
                return UNKNOWN
            if not primary_dm(db, binding, receipt, job):
                return TurnEvidence(private=False, **origin)
        else:
            # Remote Agents APIs do not create this authenticated chat job.
            # Exclude connector UUIDv5 messages even if their receipt is gone.
            request_id = job['idempotencyClientRequestId']
            if UUID(mid).version == 5 or job['isNewConversation'] not in ('0', '1'):
                return UNKNOWN
            if request_id is not None and (not request_id or request_id.startswith('trigger_')):
                return UNKNOWN
        return TurnEvidence(private=True, primary=receipt is not None,
                            owner_text=owner_text(user) if include_owner_text else None, **origin)
    except (PyMongoError, RedisError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        # No raw job, connection exception, request header or message in diagnostics.
        return UNKNOWN


def active_receipt(binding, row, job, user, now):
    return (row['pending'] is True and not row.get('failed')
            and isinstance(row['lease'], str) and bool(row['lease'])
            and row['turn_uid'] == binding['uid'] and row['turn_owner'] == binding['owner']
            and row['turn_message_id'] == user['messageId'] and row['turn_parent'] == user['parentMessageId']
            and job['idempotencyClientRequestId'] == user['messageId']
            and str(uuid5(NAMESPACE_URL, 'jarvis:dm:' + row['_id'])) == user['messageId']
            and row['submitted_at'] <= now < row['due'])


def primary_dm(db, binding, row, job):
    if ('event' in row or row['interactive'] is not True or row['turn_verified_dm'] is not True
            or row['platform'] not in ('slack', 'mattermost', 'jabber', 'telegram', 'teams')):
        return False
    for field in ('config_id', 'turn_primary_version', 'turn_activation', 'channel', 'cid',
                  'turn_sender_hash', 'epoch'):
        if not isinstance(row[field], str) or not row[field]:
            return False
    config = row['config_id']
    mapping = db.dm_channels.find_one({
        '_id': row['channel'], 'config_id': config, 'channel_type': 'D', 'cid': row['cid'],
        'epoch': row['epoch'], 'sender': row['turn_sender_hash'], 'verification': {'$exists': False},
        'origin': {'$exists': True},
    }, {'native_cid': 1, 'cid': 1})
    return bool(mapping and mapping.get('native_cid', mapping['cid']) == job['conversationId']
                and db.channel_routes.find_one({'_id': config, 'org': binding['org'], 'platform': row['platform'],
                                                'since': row['turn_activation']}, {'_id': 1})
                and db.users.find_one({'_id': binding['uid'], 'org_id': binding['org'],
                                       'primary_connection': config,
                                       'primary_version': row['turn_primary_version']}, {'_id': 1}))


def active_run(job, run):
    sid, revision = job['scheduleId'], run['configRevision']
    if (not sid or run['scheduleId'] != sid
            or run['status'] != 'started' or run.get('admissionOnly')
            or run.get('abortRequestedAt') or run.get('settledAt') or run.get('error')
            or type(revision) is not int or revision < 0 or str(revision) != job['scheduleConfigRevision']
            or not run['deliveryKey'] or job['idempotencyClientRequestId'] != run['deliveryKey']
            or run['scheduledFor'] != datetime.fromisoformat(job['scheduledFor'])):
        return False
    return True


def approved_run(db, binding, job, run):
    if job['preserveForScheduleReconcile'] != '1':
        return False
    sid, revision = job['scheduleId'], run['configRevision']
    schedule = one(chat.schedules, {'id': sid, 'user': run['user'], 'tenantId': job['tenantId']})
    if (not schedule or schedule['enabled'] is not True or schedule['target'] != 'new'
            or schedule['agent_id'] != job['agent_id'] or not job['agent_id']
            or type(schedule['configRevision']) is not int or schedule['configRevision'] != revision
            or schedule.get('chatProjectId') != run.get('chatProjectId')
            or any(schedule.get(k) for k in ('deleting', 'erased', 'deletionSuspension', 'disabledReason',
                                             'tools', 'file_ids', 'mcpConsent'))):
        return False
    approval = one(db.private_schedules, {**binding, 'schedule_id': sid})
    if (not approval or type(approval['revision']) is not int or approval['revision'] != revision
            or not isinstance(approval['approved_at'], datetime) or run['firedAt'] < approval['approved_at']):
        return False
    # Same field set and canonical encoding as BE schedules.definition_hash.
    fields = ('name', 'prompt', 'agent_id', 'cadence', 'timezone', 'target', 'chatProjectId', 'file_ids', 'enabled')
    definition = {key: schedule[key] for key in fields if schedule.get(key) is not None}
    encoded = json.dumps(definition, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return sha256(encoded).hexdigest() == approval['definition_hash']
