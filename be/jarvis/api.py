from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi_offline import FastAPIOffline
from pydantic import BaseModel, Field

from . import invitations, auth, channels, credentials, integrations, invited, jabber, mcp, mining, onboarding, resources
from .core import cfg, db, events, tracer
from .ingestion import Record, accept, search


@asynccontextmanager
async def lifespan(app):
    if cfg.jarvis_local_http and cfg.public_url.startswith('http://') and not cfg.shared_oidc:
        raise RuntimeError('Local HTTP requires LIBRECHAT_URL=<PUBLIC_URL>/chat')
    if not all((cfg.oidc_issuer, cfg.oidc_client_id, cfg.oidc_client_secret, cfg.oidc_admin_group.strip())):
        raise RuntimeError('Missing OIDC settings or OIDC_ADMIN_GROUP')
    if len({bool(cfg.jibre_url), bool(cfg.jibre_token), bool(cfg.librechat_api_url)}) != 1:
        raise RuntimeError('Configure JIBRE_URL, JIBRE_TOKEN and LIBRECHAT_API_URL together')
    tokens = [token.get_secret_value() for token in cfg.worker_tokens.values()]
    services = [t.get_secret_value() for t in
                (cfg.jarvis_mcp_token, cfg.jibre_token, cfg.jabber_config_token, cfg.jabber_mcp_token) if t is not None]
    if (any(len(t) < 24 for t in tokens) or any(len(t) < 32 for t in services)
            or (cfg.litellm_master_key and cfg.litellm_master_key.get_secret_value() in tokens + services)
            or len(set(tokens + services)) != len(tokens + services)):
        raise RuntimeError('Use distinct, strong service tokens')
    db.resource_catalog.create_index([('org', 1), ('issuer', 1), ('enabled', 1), ('groups', 1)])
    db.resource_copies.create_index([('org', 1), ('issuer', 1), ('owner', 1)])
    db.invited_rooms.create_index([('scope', 1), ('joined', 1)])
    db.chat_choices.create_index([('room', 1), ('present', 1), ('active', 1)])
    db.chat_choices.create_index([('org', 1), ('uid', 1), ('present', 1)])
    db.onboarding_outbox.create_index('expires', expireAfterSeconds=0)
    db.alfred.create_index('token_hash', unique=True)
    db.mining.create_index([('org', 1), ('platform', 1), ('status', 1), ('due', 1)])
    db.memberships.create_index('expires', expireAfterSeconds=0)
    for collection in (db.sessions, db.logins):
        collection.create_index('expires', expireAfterSeconds=0)
    db.onboarding_outbox.create_index([('service', 1), ('state', 1), ('created', 1)])
    db.enrollments.create_index([('org', 1), ('issuer', 1)],
                                partialFilterExpression={'pending_invitation': {'$exists': True}},
                                name='pending_invitations')
    stop = Event()
    Thread(target=invitations.fanout_loop, args=(stop,), daemon=True, name='invitation-fanout').start()
    if cfg.jabber_mcp_url and cfg.jabber_mcp_token and cfg.jabber_config_token:
        Thread(target=invitations.jabber_loop, args=(stop,), daemon=True, name='jabber-invites').start()
    if cfg.jibre_url:
        db.credential_sync.create_index([('org', 1), ('due', 1)])
        db.onboarding.create_index([('org', 1), ('sync_pending', 1)])
        Thread(target=credentials.run, args=(stop,), daemon=True, name='jibre-sync').start()
    try:
        yield
    finally:
        stop.set()


app = FastAPIOffline(title='Jarvis', docs_url='/api/docs', openapi_url='/api/openapi.json',
                     static_url='/api/static', redoc_url=None, lifespan=lifespan)
app.include_router(jabber.router, prefix='/api/v1')
app.include_router(mcp.router)
app.include_router(mining.router, prefix='/api/v1')
app.include_router(onboarding.router, prefix='/api/v1')
app.include_router(auth.router, prefix='/api/v1')
app.include_router(resources.router, prefix='/api/v1')
app.include_router(integrations.router, prefix='/api/v1')
app.include_router(invited.router, prefix='/api/v1')
app.include_router(channels.router, prefix='/api/v1')


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({'detail': 'Invalid request'}, 422)


@app.middleware('http')
async def protect(request: Request, call_next):
    with tracer.start_as_current_span('http', record_exception=False, set_status_on_exception=False) as span:
        try:
            response = await call_next(request)
        except Exception:
            response = JSONResponse({'detail': 'Service unavailable'}, 503)
        path = getattr(request.scope.get('route'), 'path', 'unknown')
        attrs = {'route': path, 'status': response.status_code}
        span.set_attributes(attrs)
        events.add(1, attrs)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response


@app.get('/api/health')
def health():
    return {'status': 'ok'}


@app.post('/api/v1/ingest', responses={403: {'description': 'Source not granted'},
          409: {'description': 'Version conflict'}, 503: {'description': 'Retry later'}})
def ingest(record: Record, bearer: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
    """Retry transport failures and 5xx with identical content. Acknowledge accepted or duplicate."""
    return accept(record, bearer.credentials)


@app.get('/api/v1/analytics')
def analytics(user=Depends(auth.admin)):
    row = db.analytics.find_one({'_id': cfg.org_id}) or {}
    return dict(users=db.users.count_documents({'org_id': cfg.org_id}),
                indexed=db.records.count_documents({'org': cfg.org_id, 'pending': False,
                                                     'users.0': {'$exists': True}}),
                pending=db.records.count_documents({'org': cfg.org_id, 'pending': True}),
                **{k: row.get(k, 0) for k in ('accepted', 'duplicates', 'searches')})


class Query(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


@app.post('/api/v1/search')
def find(data: Query, user=Depends(auth.current)):
    return {'results': search(user['id'], data.query)}
