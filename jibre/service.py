"""Private native LibreChat access-token issuer."""
import os
import secrets
from datetime import datetime, timezone
from functools import lru_cache
from time import time_ns

import jwt
from bson import ObjectId
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from jarvis_common.codec import normalize_email
from pydantic import BaseModel, ConfigDict, Field
from pymongo import MongoClient
from pymongo.collation import Collation
from pymongo.errors import DuplicateKeyError, PyMongoError

TOKEN = os.environ["JIBRE_TOKEN"].encode()
if len(TOKEN) < 32 or TOKEN.strip() != TOKEN:
    raise RuntimeError("Invalid Jibre configuration")
JWT_SECRET = os.environ["JWT_SECRET"]
if not JWT_SECRET.strip() or secrets.compare_digest(JWT_SECRET.encode(), TOKEN):
    raise RuntimeError("Invalid LibreChat signing secret")
TTL = 60
client = MongoClient(os.environ["MONGO_URI"], connect=False, timeoutMS=8000, tz_aware=True)
db = client.get_default_database()
app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)


@app.middleware("http")
async def authorize(request: Request, call_next):
    supplied = request.headers.get("authorization", "").encode()
    if ("cookie" in request.headers or len(request.headers.getlist("authorization")) != 1
            or not secrets.compare_digest(supplied, b"Bearer " + TOKEN)):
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


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    email: str = Field(min_length=3, max_length=320)


@lru_cache(maxsize=1)
def ensure_user_indexes():
    indexes = list(db.users.list_indexes())
    visible = [
        idx for idx in indexes if not idx.get("hidden")
        and idx.get("collation", {}).get("locale", "simple") == "simple"
    ]
    full = [idx for idx in visible if "partialFilterExpression" not in idx]
    # Stock LibreChat enforces uniqueness within the default tenant.
    email_index = next((
        idx for idx in full if idx.get("unique") and not idx.get("sparse")
        and list(idx["key"].items()) in (
            [("email", 1)], [("email", 1), ("tenantId", 1)]
        )
    ), None)
    binding_index = next((
        idx for idx in visible if list(idx["key"].items())[0] == ("openidId", 1)
        and idx.get("partialFilterExpression", {}) in ({}, {"openidId": {"$exists": True}})
    ), None)
    if not email_index or not binding_index:
        raise HTTPException(503, "Incompatible Chat user indexes")
    return email_index["name"], binding_index["name"]


def find_or_create_owner(address: str, index: str):
    def lookup():
        return list(db.users.find(
            {"email": address},
            {"provider": 1, "openidId": 1, "openidIssuer": 1, "idOnTheSource": 1,
             "email": 1, "tenantId": 1, "jibreProvisioned": 1, "banned": 1,
             "disabled": 1, "expiresAt": 1},
            collation=Collation("simple"),
        ).hint(index).limit(2))

    matches = lookup()
    if not matches:
        now = datetime.now(timezone.utc)
        # Stock OpenID email fallback binds the real subject on first login.
        user = {
            "_id": ObjectId(), "email": address, "emailVerified": False,
            "provider": "openid", "role": "USER", "jibreProvisioned": True,
            "username": "", "name": address, "plugins": [], "refreshToken": [],
            "twoFactorEnabled": False, "termsAccepted": False,
            "createdAt": now, "updatedAt": now, "__v": 0,
        }
        try:
            db.users.insert_one(user)
            return user
        except DuplicateKeyError:
            # Another token request or native sign-in may have won the insert.
            matches = lookup()
            if not matches:
                raise
    if len(matches) != 1:
        raise HTTPException(409, "Ambiguous Chat owner")
    return matches[0]


def resolve_owner(email: str):
    address = normalize_email(email)
    if (address.count("@") != 1 or not all(address.split("@"))
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in address)):
        raise HTTPException(422, "Invalid email")
    email_index, binding_index = ensure_user_indexes()
    user = find_or_create_owner(address, email_index)
    tenant = user.get("tenantId")
    if (not isinstance(user["_id"], ObjectId) or user.get("email") != address
            or user.get("provider") != "openid"
            or (tenant is not None and not isinstance(tenant, ObjectId)
                and not (isinstance(tenant, str) and tenant.strip()))):
        raise HTTPException(409, "Unverified Chat owner")

    if "openidId" not in user:
        if (user.get("jibreProvisioned") is not True or tenant is not None
                or "openidIssuer" in user or "idOnTheSource" in user):
            raise HTTPException(409, "Unverified Chat binding")
        account = user
    else:
        if not isinstance(user["openidId"], str) or not user["openidId"].strip():
            raise HTTPException(409, "Unverified Chat binding")
        # Confirm the unique OpenID binding still points to the same owner and tenant.
        bindings = list(db.users.find(
            {"provider": "openid", "openidId": user["openidId"]},
            {"tenantId": 1, "banned": 1, "disabled": 1, "expiresAt": 1},
            collation=Collation("simple"),
        ).hint(binding_index).limit(2))
        if (len(bindings) != 1 or bindings[0]["_id"] != user["_id"]
                or bindings[0].get("tenantId") != tenant):
            raise HTTPException(409, "Unverified Chat binding")
        account = bindings[0]
    expiry = account.get("expiresAt")
    if (account.get("banned") or account.get("disabled")
            or (expiry is not None and (not isinstance(expiry, datetime)
                                       or expiry <= datetime.now(timezone.utc)))):
        raise HTTPException(403, "Inactive owner")
    return str(user["_id"])


@app.post("/v1/token")
def issue(body: TokenRequest):
    owner_id = resolve_owner(body.email)
    issued_ms = time_ns() // 1_000_000
    issued = issued_ms // 1000
    token = jwt.encode(
        {"id": owner_id, "iat": issued, "issuedAtMs": issued_ms, "exp": issued + TTL},
        JWT_SECRET, algorithm="HS256",
    )
    return {"access_token": token, "expires_in": TTL, "owner_id": owner_id}
