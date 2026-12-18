"""Private, single-issuer LibreChat delegation for the trusted Jarvis backend."""
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal

from bson import ObjectId
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from pymongo.write_concern import WriteConcern

TOKEN = os.environ["JIBRE_TOKEN"].encode()
if len(TOKEN) < 32 or TOKEN.strip() != TOKEN:
    raise RuntimeError("Invalid Jibre configuration")
TTL = 60
client = MongoClient(os.environ["MONGO_URI"], connect=False, timeoutMS=8000, tz_aware=True)
db = client.get_default_database()
grants = db.jibre_grants.with_options(write_concern=WriteConcern("majority"))
app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)


@app.middleware("http")
async def authorize(request: Request, call_next):
    supplied = request.headers.get("authorization", "").encode()
    if not secrets.compare_digest(supplied, b"Bearer " + TOKEN):
        return Response(status_code=401)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(request, error):
    return Response(status_code=422)


@app.exception_handler(PyMongoError)
async def database_error(request, error):
    return Response(status_code=503)


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    owner_id: str = Field(pattern="^[0-9a-f]{24}$")
    subject: str = Field(min_length=1, max_length=255)
    purpose: Literal["keys", "chat"]


@lru_cache(maxsize=1)
def ensure_expiry():
    grants.create_index("expiresAt", expireAfterSeconds=0)


@app.post("/v1/token")
def issue(body: Grant):
    ensure_expiry()
    users = list(db.users.find(
        {"provider": "openid", "openidId": body.subject},
        {"tenantId": 1, "banned": 1, "disabled": 1, "expiresAt": 1},
    ).limit(2))
    if len(users) != 1 or users[0]["_id"] != ObjectId(body.owner_id):
        raise HTTPException(409, "Unverified LibreChat owner")
    user = users[0]
    now = datetime.now(timezone.utc)
    expiry = user.get("expiresAt")
    if (user.get("banned") or user.get("disabled") or
            (expiry is not None and (not isinstance(expiry, datetime) or expiry <= now))):
        raise HTTPException(403, "Inactive owner")
    token = secrets.token_urlsafe(32)
    grants.insert_one({
        "_id": hashlib.sha256(token.encode()).hexdigest(),
        **body.model_dump(), "tenantId": user.get("tenantId"),
        "issuedAt": now, "expiresAt": now + timedelta(seconds=TTL),
    })
    return {"access_token": token, "expires_in": TTL}
