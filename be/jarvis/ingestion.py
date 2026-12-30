import hmac
import re
import time
import httpx
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .core import cfg, count, db, digest, events, now


class Access(BaseModel):
    model_config = ConfigDict(extra='forbid')
    users: list[str] = Field(max_length=1000)
    resolved: bool


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    source_id: str = Field(min_length=1, max_length=256)
    record_id: str = Field(min_length=1, max_length=1024)
    source_version: int = Field(ge=1, le=2**63 - 1)
    operation: Literal['upsert', 'delete']
    provenance: dict
    access: Access | None = None
    content: str | None = Field(default=None, max_length=500000)

    @model_validator(mode='after')
    def validate_shape(self):
        if self.operation == 'upsert' and (self.content is None or self.access is None):
            raise ValueError('Missing content or access')
        if self.operation == 'delete' and (self.content is not None or self.access is not None):
            raise ValueError('Delete must omit content and access')
        return self


def accept(record, token):
    if record.source_id.startswith("mining:") or not any(hmac.compare_digest(token.encode(), p.token.get_secret_value().encode())
               and record.source_id in p.sources for p in cfg.producers):
        raise HTTPException(403, 'Source not granted')
    return persist_record(record)


def persist_record(record, *, graph_binding=None, graph_lease=None):
    if record.source_id.startswith(('mining:', 'alfred:')):
        raise HTTPException(403, 'Reserved source')
    from .imports import write, resources
    if graph_binding is None and record.source_id.startswith('graph:'):
        raise HTTPException(403, 'Reserved Graph source')
    body = record.model_dump()
    if graph_binding:
        body['graph_binding'] = graph_binding
    users = record.access.users if record.access and record.access.resolved else []
    if not graph_binding and users and db.users.count_documents({'_id': {'$in': users}, 'org_id': cfg.org_id,
                                            'profile': {'$exists': True}}) != len(set(users)):
        users = []
    key = digest(cfg.org_id, record.source_id, record.record_id)
    with resources() as stores:
        def check():
            if not graph_binding and users and db.users.count_documents({'_id': {'$in': users}, 'org_id': cfg.org_id,
                                                   'profile': {'$exists': True}}) != len(set(users)):
                raise HTTPException(409, 'Source grant changed')
            if not graph_binding:
                return
            from .graph_accounts import graph_grant, permitted, principal
            grant = graph_grant(record.source_id, graph_binding, lease=graph_lease, due={'$gt': now()})
            if not permitted(grant) or (record.operation == 'upsert' and users != [principal(grant)]):
                raise HTTPException(503, 'Graph lease changed')

        scope = {'platform': 'graph', 'binding': graph_binding} if graph_binding else {'platform': 'producer'}
        status = write(stores, key, body, users, scope=scope, check=check, automatic=bool(graph_binding))
        check()
    count('duplicates' if status == 'duplicate' else 'accepted')
    return {'status': status}


def diagnostic(error):
    """Only report stages and codes. Requests, URLs and response text can contain secrets."""
    seen, codes = set(), []
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        detail = type(error).__name__
        trace = error.__traceback__
        while trace:
            frame = trace.tb_frame
            if frame.f_globals.get('__name__', '').startswith('jarvis.'):
                detail = f'{frame.f_code.co_name}:{trace.tb_lineno} {type(error).__name__}'
            trace = trace.tb_next
        response = getattr(error, 'response', None)
        if isinstance(response, dict):
            code = str(response.get('Error', {}).get('Code', ''))
            operation = getattr(error, 'operation_name', '')
            if re.fullmatch('[a-zA-Z0-9_-]{1,64}', code):
                detail += f' {operation} code={code}'
        elif isinstance(response, httpx.Response):
            detail += f' HTTP={response.status_code}'
            try:
                reason = response.json()['error']
                for field, code in (('code', reason['type']),
                                    ('cause', (reason.get('root_cause') or [{}])[0].get('type', ''))):
                    if re.fullmatch('[a-z_]{1,64}', code):
                        detail += f' {field}={code}'
            except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                pass
        codes.append(detail)
        error = error.__cause__ or error.__context__
    return ' / '.join(codes)


def index_loop():
    next_sweep = 0
    recovering = True
    while True:
        try:
            from .imports import reconcile
            sweep = time.monotonic() >= next_sweep
            reconcile(sweep=sweep)
            if recovering:
                print('Index reconciliation complete', flush=True)
                recovering = False
            if sweep:
                next_sweep = time.monotonic() + 3600
            time.sleep(15)
        except Exception as exc:
            recovering = True
            events.add(1, {'operation': 'index_error'})
            print('Index reconciliation deferred', diagnostic(exc), flush=True)
            time.sleep(5)


def search(user_id, query):
    from .feed import keyword
    return keyword(user_id, query)
