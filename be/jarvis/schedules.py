"""Owner-bound LibreChat v0.8.9 Scheduled Chats. LibreChat owns all execution."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from . import libre, native_skills
from .core import cfg, db, digest, mongo, now

DAYS = ('sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat')
Day = Literal['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']
TIME = r'^([01][0-9]|2[0-3]):[0-5][0-9]$'
JARVIS_TOOLS = ['sys__all__sys_mcp_jarvis']
TOOLS = {
    'schedule_list': 'List the owner’s LibreChat schedules, saved agents and project requirements.',
    'schedule_upsert': 'Create or update one named native scheduled chat. Omit workdays for daily runs.',
    'agent_create': 'Create or reuse a matching owner-authored LibreChat agent with this server’s tools.',
}


class Recurring(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    timezone: str = Field(min_length=1, max_length=128)
    agent_id: str | None = Field(default=None, min_length=1, max_length=256)
    project_id: str | None = Field(default=None, min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=256)
    prompt: str = Field(min_length=1, max_length=32000)
    private: bool = Field(default=False, description='Approve PRIVATE tools for future runs of this exact revision.')
    time: str = Field(pattern=TIME)
    workdays: list[Day] | None = Field(default=None, min_length=1, max_length=7)

    @field_validator('timezone')
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('Unknown timezone') from None
        return value


class Agent(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=256)
    instructions: str = Field(min_length=1, max_length=32000)


class ExecutionAgent(Agent):
    execute_code: bool = Field(default=False, description='Enable native Run Code for this agent.')
    programmatic_tools: list[str] = Field(
        default_factory=list, json_schema_extra={'uniqueItems': True},
        description='Distinct bare tool names from this server to allow from code as well as directly. Requires execute_code.')


MODELS = {'schedule_upsert': Recurring,
          'agent_create': Agent if cfg.jarvis_code_execution_mode == 'disabled' else ExecutionAgent}


def schema(name):
    read = name == 'schedule_list'
    inputs = {'type': 'object', 'properties': {}, 'additionalProperties': False} if read else MODELS[name].model_json_schema()
    return dict(name=name, description=TOOLS[name], inputSchema=inputs, annotations={'readOnlyHint': read})


def unavailable():
    return HTTPException(503, 'LibreChat scheduling unavailable. Check Scheduled Chats and agent access.')


def definition_hash(row):
    fields = ('name', 'prompt', 'agent_id', 'cadence', 'timezone', 'target', 'chatProjectId', 'file_ids', 'enabled')
    definition = {key: row[key] for key in fields if row.get(key) is not None}
    return sha256(json.dumps(definition, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


class Native:
    def __init__(self, uid, owner, proof):
        self.uid = uid
        self.owner, self.email = native_skills.identity(uid)
        if self.owner != owner:
            raise HTTPException(403, 'Owner binding changed')
        self.proof = proof
        self.scope = dict(org=cfg.org_id, uid=uid, owner=owner)
        self.headers = libre.authorization(self.owner, self.email)

    def request(self, method, path, **kwargs):
        if native_skills.identity(self.uid) != (self.owner, self.email):
            raise HTTPException(403, 'Owner binding changed')
        try:
            response = httpx.request(method, cfg.librechat_internal_url + '/api/' + path, headers=self.headers,
                                     timeout=12, trust_env=False, follow_redirects=False, **kwargs)
            if response.status_code in (401, 403):
                raise HTTPException(403, 'Check native Scheduled Chats use, create and agent permissions.')
            if response.status_code in (409, 410):
                raise HTTPException(409, 'Native settings changed. Check schedule_list before making another change.')
            if response.status_code == 400:
                raise HTTPException(422, 'LibreChat rejected the request. Check agent, model, project, cadence and MCP setup.')
            if response.status_code != (201 if method == 'POST' else 200):
                raise ValueError
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (httpx.HTTPError, ValueError, RecursionError):
            if method != 'GET':
                raise HTTPException(503, 'Native write unconfirmed. Check schedule_list before retrying.') from None
            raise unavailable() from None

    def agents(self):
        owned, cursors = {}, set()
        params = {'limit': 100}
        for _ in range(50):
            page = self.request('GET', 'agents', params=params)
            if not isinstance(page.get('data'), list):
                raise unavailable()
            for agent in page['data']:
                if agent.get('author') == self.owner:
                    owned[agent['id']] = agent.get('name') or agent['id']
            if page.get('has_more') is False:
                return owned
            cursor = page.get('after')
            if page.get('has_more') is not True or not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise unavailable()
            cursors.add(cursor)
            params['cursor'] = cursor
        raise unavailable()

    def agent_create(self, options):
        if not cfg.librechat_model or not cfg.librechat_endpoint:
            raise HTTPException(503, 'Configure LIBRECHAT_MODEL and LIBRECHAT_ENDPOINT on the API.')
        # The native create route has no idempotency key. Serialize lookup and creation across replicas.
        lease = uuid4().hex
        scope = {'_id': self.uid, 'org': cfg.org_id, 'owner': self.owner, 'uid': self.uid}
        claimed = db.onboarding.update_one(
            {**scope, 'verified_until': {'$gt': now()},
             '$or': [{'agent_create': {'$exists': False}}, {'agent_create.until': {'$lte': now()}}]},
            {'$set': {'agent_create': {'id': lease, 'until': now() + timedelta(minutes=2)}}})
        if not claimed.matched_count:
            raise HTTPException(409, 'Agent creation in progress. Check schedule_list.')
        try:
            matches = [key for key, name in self.agents().items()
                       if name.strip().casefold() == options.name.casefold()]
            if len(matches) > 1:
                raise HTTPException(409, 'Multiple owned agents match. Review them in LibreChat.')
            body = dict(name=options.name, instructions=options.instructions, provider=cfg.librechat_endpoint,
                        model=cfg.librechat_model, tools=JARVIS_TOOLS,
                        skills_enabled=True, skills_scope='all')
            if isinstance(options, ExecutionAgent) and options.execute_code:
                body['tools'] = [*JARVIS_TOOLS, 'execute_code']
                if options.programmatic_tools:
                    body['tool_options'] = {
                        f'{name}_mcp_jarvis': {'allowed_callers': ['direct', 'code_execution']}
                        for name in options.programmatic_tools}
            if matches:
                key = matches[0]
            else:
                if not db.onboarding.find_one({**scope, 'agent_create.id': lease,
                                               'agent_create.until': {'$gt': now()}}, {'_id': 1}):
                    raise HTTPException(409, 'Agent setup expired. Check schedule_list.')
                key = self.request('POST', 'agents', json=body).get('id')
            if not isinstance(key, str) or not re.fullmatch(r'agent_[A-Za-z0-9_-]+', key):
                raise unavailable()
            agent = self.request('GET', 'agents/' + key + '/expanded')
            if (agent.get('id') != key or agent.get('author') != self.owner
                    or any(agent.get(k) != v for k, v in body.items())
                    or ('tool_options' not in body and agent.get('tool_options'))
                    or any(agent.get(k) for k in ('isPublic', 'instructionsPrompt', 'actions', 'edges', 'agent_ids'))):
                raise HTTPException(409, 'Agent settings differ. Review the saved agent in LibreChat.')
            return dict(agent_id=key, name=options.name, created=not matches)
        finally:
            db.onboarding.update_one({**scope, 'agent_create.id': lease}, {'$unset': {'agent_create': ''}})

    def check(self, row):
        if (not isinstance(row, dict) or row.get('user') != self.owner
                or not isinstance(row.get('name'), str) or not isinstance(row.get('id'), str)
                or not re.fullmatch(r'[A-Za-z0-9_-]+', row['id'])):
            raise unavailable()

    def approval_key(self, schedule_id):
        return digest('schedule-approval', cfg.org_id, self.uid, self.owner, schedule_id)

    def save_scope(self, row, private, previous):
        from .contact import authorized

        key = self.approval_key(row['id'])
        selector = dict(self.scope, _id=key, schedule_id=row['id'])
        revision = row.get('configRevision')
        if private and (type(revision) is not int or revision < 0 or row.get('hasMCPConsent')
                        or row.get('file_ids') or row.get('disabledReason') or row.get('enabled') is not True):
            raise HTTPException(409, 'Review the native schedule revision, files and consent before private approval.')

        def write(session):
            if not authorized(self.uid, dict(owner=self.owner, proof=self.proof), session):
                raise HTTPException(403, 'Owner unavailable')
            # Serialize with user deletion and reject concurrent privacy edits.
            if not db.users.update_one({'_id': self.uid, 'org_id': cfg.org_id},
                                       {'$inc': {'schedule_scope_revision': 1}}, session=session).matched_count:
                raise HTTPException(403, 'Owner unavailable')
            current = db.private_schedules.find_one(selector, session=session)
            if current != previous:
                raise HTTPException(409, 'Schedule approval changed. Check schedule_list.')
            if not private:
                db.private_schedules.delete_one(selector, session=session)
                return None
            approval = dict(selector, revision=revision, definition_hash=definition_hash(row), approved_at=now())
            db.private_schedules.replace_one(selector, approval, upsert=True, session=session)
            return approval

        with mongo.start_session() as session:
            return session.with_transaction(write)

    def run(self, options):
        listing = self.request('GET', 'schedules')
        rows, limits = listing['schedules'], listing['limits']
        if not isinstance(rows, list) or not isinstance(limits, dict):
            raise unavailable()
        for row in rows:
            self.check(row)
        agents = self.agents()
        approvals = {entry['schedule_id']: entry for entry in db.private_schedules.find(self.scope)}
        if options is None:
            return dict(schedules=[summary(row, limits, approvals.get(row['id'])) for row in rows], limits=limits,
                        agents=[dict(agent_id=key, name=value) for key, value in agents.items()])

        name = options.name
        matches = [row for row in rows if row['name'].strip().casefold() == name.casefold()]
        if len(matches) > 1:
            raise HTTPException(409, 'Multiple matching schedules. Resolve duplicate names in LibreChat.')
        old = matches[0] if matches else {}
        if options.private and (old.get('file_ids') or old.get('hasMCPConsent')):
            raise HTTPException(409, 'Review existing files and consent in LibreChat before private approval.')
        agent = options.agent_id or old.get('agent_id')
        if not agent and len(agents) == 1:
            agent = next(iter(agents))
        if agent not in agents:
            raise HTTPException(422, 'Choose an owned saved LibreChat agent from schedule_list or create one first.')
        project = options.project_id or old.get('chatProjectId') or limits.get('projectId')
        if limits.get('requireProject') and not project:
            raise HTTPException(422, 'Select the owner’s LibreChat project for this scheduled chat.')
        hour, minute = map(int, options.time.split(':'))
        cadence = dict(frequency='daily', hour=hour, minute=minute)
        if options.workdays:
            cadence.update(frequency='weekly', daysOfWeek=sorted(DAYS.index(day) for day in options.workdays))
        body = dict(name=name, prompt=options.prompt, agent_id=agent, timezone=options.timezone, cadence=cadence,
                    target='new', enabled=True)
        if project:
            body['chatProjectId'] = project
        if not old:
            key = digest('native-schedule', cfg.org_id, self.owner, name.casefold())
            result = self.request('POST', 'schedules', json=dict(body, clientRequestId=key))
        else:
            changes = {k: v for k, v in body.items() if old.get(k) != v}
            result = old
            if changes:
                revision = old.get('configRevision')
                if type(revision) is not int or revision < 0:
                    raise HTTPException(409, 'Schedule revision unavailable. Review it in LibreChat.')
                result = self.request('PATCH', 'schedules/' + old['id'],
                                      json=dict(changes, expectedConfigRevision=revision))
        self.check(result)
        if (old and result['id'] != old['id']) or any(result.get(k) != v for k, v in body.items()):
            raise HTTPException(409, 'Schedule changed. Verify the saved settings in schedule_list.')
        stamp = datetime.fromisoformat(result.get('nextRunAt') or '')
        if stamp.tzinfo is None or stamp <= now():
            raise unavailable()
        approval = self.save_scope(result, options.private, approvals.get(result['id']))
        return summary(result, limits, approval)


def summary(row, limits, approval):
    result = {k: row[k] for k in ('id', 'name', 'agent_id', 'timezone', 'cadence', 'enabled',
                                   'nextRunAt', 'chatProjectId', 'disabledReason') if k in row}
    result['private'] = bool(approval and type(row.get('configRevision')) is int
                             and type(approval.get('revision')) is int
                             and approval['revision'] == row['configRevision']
                             and row.get('enabled') is True and not row.get('disabledReason')
                             and not row.get('hasMCPConsent') and approval.get('approved_at')
                             and approval.get('definition_hash') == definition_hash(row))
    if limits.get('mcpConsent') and not row.get('hasMCPConsent'):
        result['notice'] = 'Review unattended MCP consent in LibreChat before relying on scheduled tools.'
    return result


def call(uid, owner, proof, name, args, visible):
    if name == 'schedule_list' and args != {}:
        raise HTTPException(422, 'schedule_list takes no arguments')
    try:
        options = MODELS[name].model_validate(args) if name in MODELS else None
        if isinstance(options, ExecutionAgent) and options.programmatic_tools:
            selected = options.programmatic_tools
            if not options.execute_code or len(set(selected)) != len(selected):
                raise HTTPException(422, 'Programmatic tools require execute_code=true and distinct names.')
            if not all(visible(uid, tool) for tool in selected):
                raise HTTPException(403, 'Select only available tools by bare name from tools/list.')
        if isinstance(options, Agent):
            return Native(uid, owner, proof).agent_create(options)
        if options and options.workdays and len(set(options.workdays)) != len(options.workdays):
            raise HTTPException(422, 'Specify each workday once.')
        return Native(uid, owner, proof).run(options)
    except ValidationError:
        if name == 'agent_create':
            if cfg.jarvis_code_execution_mode == 'disabled':
                raise HTTPException(422, 'Run Code is disabled. Supply only name and instructions for direct calls.') from None
            raise HTTPException(422, 'Check name, instructions, execute_code boolean and programmatic_tools list.') from None
        raise HTTPException(422, 'Check the IANA timezone, HH:MM time, private boolean and required schedule fields.') from None
    except (libre.Denied, httpx.HTTPError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
        raise unavailable() from None
