from contextlib import asynccontextmanager

from fastapi import Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi_offline import FastAPIOffline
from pydantic import BaseModel, Field

from . import auth, integrations
from .core import cfg, db, events, tracer
from .ingestion import Record, accept, search


@asynccontextmanager
async def lifespan(app):
    if not all((cfg.oidc_issuer, cfg.oidc_client_id, cfg.oidc_client_secret, cfg.admin_emails)):
        raise RuntimeError('Missing OIDC or administrator settings')
    for collection in (db.sessions, db.logins):
        collection.create_index('expires', expireAfterSeconds=0)
    yield


app = FastAPIOffline(title='Jarvis', docs_url='/api/docs', openapi_url='/api/openapi.json',
                     static_url='/api/static', redoc_url=None, lifespan=lifespan)
app.include_router(auth.router, prefix='/api/v1')
app.include_router(integrations.router, prefix='/api/v1')


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({'detail': 'Invalid request'}, 422)


@app.middleware('http')
async def protect(request: Request, call_next):
    if (request.method not in ('GET', 'HEAD', 'OPTIONS') and request.url.path != '/api/v1/ingest'
            and request.headers.get('origin') != cfg.public_url):
        return JSONResponse({'detail': 'Origin rejected'}, 403)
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
