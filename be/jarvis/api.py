from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi_offline import FastAPIOffline
from pydantic import BaseModel, Field

from alfred_connector import router as alfred_router
from jarvis_common.indexes import api_indexes, credential_indexes

from . import (auth, calendar, channels, credentials, deletion, integrations, invitations, invited, jabber,
               graph_accounts, intervals, mail, mcp, mining, onboarding, personal, resources, restrictions)
from .core import cfg, db, events, tracer
from .ingestion import Record, accept, search
from .imports import elastic_tls, totals


@asynccontextmanager
async def lifespan(app):
    if cfg.jarvis_local_http and cfg.public_url.startswith('http://') and not cfg.local_chat_origin:
        raise RuntimeError('Local HTTP requires LIBRECHAT_URL=<PUBLIC_URL>/chat')
    if not all((cfg.oidc_issuer, cfg.oidc_client_id, cfg.oidc_client_secret, cfg.oidc_admin_group.strip())):
        raise RuntimeError('Missing OIDC settings or OIDC_ADMIN_GROUP')
    elastic_tls()
    auth.oidc_tls()  # Fail startup if the configured OIDC trust file cannot be loaded.
    if cfg.jibre_url and not cfg.librechat_internal_url:
        raise RuntimeError('Jibre requires JIBRE_URL and LIBRECHAT_INTERNAL_URL')
    keys = [key.get_secret_value() for key in cfg.connector_credential_keys.values()]
    reserved = {secret.get_secret_value() for secret in (cfg.encryption_key, cfg.litellm_master_key) if secret}
    if (set(cfg.connectors_enabled) - cfg.connector_credential_keys.keys()
            or any(len(key) < 32 or not key.isascii() or not key.strip() for key in keys)
            or len(keys) != len(set(keys)) or reserved.intersection(keys)):
        raise RuntimeError('Supply a distinct CONNECTOR_CREDENTIAL_KEYS secret per enabled connector')
    api_indexes(db)
    calendar.indexes()
    stop = Event()
    Thread(target=invitations.fanout_loop, args=(stop,), daemon=True, name='invitation-fanout').start()
    for platform in ('jabber', 'teams', 'telegram'):
        if platform in cfg.connectors_enabled and invitations.sender_ready(platform):
            Thread(target=invitations.sender_loop, args=(stop, platform), daemon=True,
                   name=platform + '-invites').start()
    if cfg.jibre_url:
        credential_indexes(db)
        Thread(target=resources.push_loop, args=(stop,), daemon=True, name='skill-push').start()
        Thread(target=credentials.run, args=(stop,), daemon=True, name='jibre-sync').start()
    try:
        yield
    finally:
        stop.set()


app = FastAPIOffline(title='Service API', docs_url='/api/docs', openapi_url='/api/openapi.json',
                     static_url='/api/static', redoc_url=None, lifespan=lifespan)
app.include_router(alfred_router)
app.include_router(calendar.router, prefix='/api/v1')
app.include_router(deletion.router, prefix='/api/v1')
app.include_router(jabber.router, prefix='/api/v1')
workers = FastAPI(openapi_url=None, redirect_slashes=False)
chat = FastAPI(openapi_url=None, redirect_slashes=False)
for router in (channels.private, mining.private, mail.private, personal.private):
    workers.include_router(router, prefix='/api/v1')
chat.include_router(mcp.router)
app.include_router(graph_accounts.router, prefix='/api/v1')
app.include_router(mining.router, prefix='/api/v1')
app.include_router(onboarding.router, prefix='/api/v1')
app.include_router(auth.router, prefix='/api/v1')
app.include_router(resources.router, prefix='/api/v1')
app.include_router(restrictions.router, prefix='/api/v1')
app.include_router(integrations.router, prefix='/api/v1')
app.include_router(invited.router, prefix='/api/v1')
app.include_router(mail.router, prefix='/api/v1')
app.include_router(channels.router, prefix='/api/v1')


@workers.exception_handler(RequestValidationError)
@chat.exception_handler(RequestValidationError)
@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    parts = request.url.path.strip('/').split('/')
    if (parts[:3] == ['api', 'v1', 'settings'] and len(parts) in (4, 5)
            and parts[3] in intervals.CHAT | intervals.SYNC_PLATFORMS
            and request.method in ('PATCH', 'POST', 'PUT')
            and (len(parts) == 4 or request.method != 'POST') and isinstance(exc.body, dict)):
        if parts[3] == 'email' and any('trusted_authserv_id' in e['loc'] for e in exc.errors()):
            return JSONResponse({'detail': 'Email requires a valid trusted_authserv_id hostname.'}, 422)
        try:
            intervals.validate(parts[3], exc.body, partial=request.method == 'PATCH', code=422)
        except intervals.ContractError as error:
            return JSONResponse({'detail': error.detail}, 422)
    return JSONResponse({'detail': 'Invalid request'}, 422)


@workers.middleware('http')
@chat.middleware('http')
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
                **totals(),
                **{k: row.get(k, 0) for k in ('accepted', 'duplicates', 'searches')})


class Query(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


@app.post('/api/v1/search')
def find(data: Query, user=Depends(auth.current)):
    return {'results': search(user['id'], data.query)}


LISTENERS = {8000: workers, 8001: app, 8002: chat}


async def dispatch(scope, receive, send):
    # Uvicorn derives server from getsockname() on the accepted socket.
    # Only the public app owns startup, background loops and shutdown.
    target = app if scope['type'] == 'lifespan' else LISTENERS[scope['server'][1]]
    await target(scope, receive, send)
