"""Private, single-issuer Chat delegation for the trusted backend."""
import hashlib
import http.client
import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from bson import ObjectId
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from jarvis_common.indexes import grant_indexes
from jarvis_common.mongo import JibreGrant
from pydantic import BaseModel, ConfigDict, Field
from pymongo import MongoClient
from pymongo.collation import Collation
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
    grant_indexes(grants)


def active_owner(body: Grant):
    users = list(db.users.find(
        {"provider": "openid", "openidId": body.subject},
        {"tenantId": 1, "banned": 1, "disabled": 1, "expiresAt": 1},
    ).limit(2))
    if len(users) != 1 or users[0]["_id"] != ObjectId(body.owner_id):
        raise HTTPException(409, "Unverified Chat owner")
    user = users[0]
    now = datetime.now(timezone.utc)
    expiry = user.get("expiresAt")
    if (user.get("banned") or user.get("disabled") or
            (expiry is not None and (not isinstance(expiry, datetime) or expiry <= now))):
        raise HTTPException(403, "Inactive owner")
    return user


@app.post("/v1/token")
def issue(body: Grant):
    ensure_expiry()
    user = active_owner(body)
    now = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(32)
    grant = JibreGrant(
        _id=hashlib.sha256(token.encode()).hexdigest(),
        owner_id=body.owner_id,
        subject=body.subject,
        purpose=body.purpose,
        tenantId=user.get("tenantId"),
        issuedAt=now,
        expiresAt=now + timedelta(seconds=TTL),
    )
    grants.insert_one(grant)
    # A deletion sweep may have run between the owner lookup and insert.
    try:
        if active_owner(body).get("tenantId") != grant["tenantId"]:
            raise HTTPException(409, "Chat owner changed")
    except (HTTPException, PyMongoError):
        grants.delete_one({"_id": grant["_id"]})
        raise
    return {"access_token": token, "expires_in": TTL}


class DeleteOwner(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    subject: str = Field(min_length=1, max_length=255)
    owner_id: str | None = Field(pattern="^[0-9a-f]{24}$")


# Only direct owner fields. Never follow references to collaborators, group
# members, external accounts or the resources a user merely has access to.
OWNER_FIELDS = {
    "tokens": "userId", "keys": "userId",
    "apikeys": "userId", "pluginauths": "userId", "balances": "user",
    "transactions": "user", "memories": "userId", "presets": "user",
    "conversationtags": "user", "sharedlinks": "user", "shares": "user",
    "messages": "user", "conversations": "user", "files": "user",
}


def purge_storage(token: str) -> None:
    # Never forward the service bearer, follow redirects or use a proxy.
    try:
        target = urlsplit(os.environ.get("LIBRECHAT_API_URL", ""))
        if (target.scheme not in ("http", "https") or not target.hostname
                or target.username is not None or target.path not in ("", "/")
                or target.query or target.fragment):
            raise HTTPException(503, "Chat storage unavailable")
        transport = http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
        conn = transport(target.hostname, target.port, timeout=8)
        try:
            conn.request("DELETE", "/internal/owner-storage",
                         headers={"Authorization": "Bearer " + token})
            if conn.getresponse().status != 204:
                raise HTTPException(503, "Chat storage cleanup incomplete")
        finally:
            conn.close()
    except (OSError, ValueError, http.client.HTTPException):
        raise HTTPException(503, "Chat storage unavailable") from None


@app.delete("/v1/users", status_code=204)
def delete_owner(body: DeleteOwner) -> Response:
    # Use the same single-issuer database as grant issuance. Keep the user
    # until the last write so a partial failure can be retried by subject.
    store = db.with_options(write_concern=WriteConcern("majority"))
    exact = Collation("simple")
    identity = {"provider": "openid", "openidId": body.subject}
    matches = list(store.users.find(
        identity, {"tenantId": 1, "provider": 1, "openidId": 1}, collation=exact,
    ).limit(2))
    expected = ObjectId(body.owner_id) if body.owner_id else None
    if not matches:
        if expected is not None:
            if store.users.find_one({"_id": expected}, {"_id": 1}):
                raise HTTPException(409, "Chat owner mismatch")
            grants.delete_many({"owner_id": body.owner_id, "subject": body.subject})
        return Response(status_code=204)
    owner = matches[0]["_id"]
    tenant = matches[0].get("tenantId")
    if (len(matches) != 1 or matches[0].get("provider") != "openid"
            or matches[0].get("openidId") != body.subject or not isinstance(owner, ObjectId)
            or (expected is not None and expected != owner)
            or (tenant is not None and not isinstance(tenant, (ObjectId, str)))):
        raise HTTPException(409, "Unverified Chat owner")
    selector = {**identity, "_id": owner, "tenantId": tenant}
    token = secrets.token_urlsafe(32)
    disabled = store.users.update_one(
        selector, {"$set": {
            "disabled": True, "banned": True,
            "jibrePurgeDigest": hashlib.sha256(token.encode()).hexdigest(),
            "jibrePurgeUntil": datetime.now(timezone.utc) + timedelta(seconds=TTL),
        }}, collation=exact,
    )
    if not disabled.matched_count:
        raise HTTPException(409, "Chat owner changed")
    grants.delete_many({"owner_id": str(owner)})

    def remove_owned(collection: str, field: str) -> None:
        store[collection].delete_many({
            field: {"$in": [owner, str(owner)], "$not": {"$type": "array"}},
            "$or": [{"tenantId": tenant}, {"tenantId": {"$exists": False}}],
        }, collation=exact)

    remove_owned("sessions", "user")
    purge_storage(token)
    for collection, field in OWNER_FIELDS.items():
        remove_owned(collection, field)
    removed = store.users.delete_one({**selector, "disabled": True}, collation=exact)
    if not removed.deleted_count:
        raise HTTPException(409, "Chat owner changed")
    return Response(status_code=204)
