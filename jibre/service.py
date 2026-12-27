"""Private native LibreChat access-token issuer."""
import os
from datetime import datetime, timezone
from functools import lru_cache
from time import time_ns

import jwt
from bson import ObjectId
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from jarvis_common.codec import is_telegram_address, normalize_email, telegram_address
from pydantic import BaseModel, ConfigDict, Field
from pymongo import MongoClient
from pymongo.collation import Collation
from pymongo.errors import DuplicateKeyError, PyMongoError

JWT_SECRET = os.environ["JWT_SECRET"]
if not JWT_SECRET.strip():
    raise RuntimeError("Invalid LibreChat signing secret")
TTL = 60
GUEST_PROVIDER = "jarvis-telegram"
SIGN_IN_FIELDS = (
    "openidId", "openidIssuer", "idOnTheSource", "googleId", "facebookId",
    "samlId", "ldapId", "githubId", "discordId", "appleId", "password",
    "emailChangedAt", "twoFactorEnrolledAt", "totpSecret", "pendingTotpSecret",
)
client = MongoClient(os.environ["MONGO_URI"], connect=False, timeoutMS=8000, tz_aware=True)
db = client.get_default_database()
app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)


@app.middleware("http")
async def prevent_caching(request: Request, call_next):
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


def find_or_create_owner(address: str, index: str, guest_uid: str | None):
    projection: dict[str, object] = {
        "provider": 1, "openidId": 1, "openidIssuer": 1, "idOnTheSource": 1,
        "email": 1, "tenantId": 1, "jibreProvisioned": 1, "banned": 1,
        "disabled": 1, "expiresAt": 1, "jibreTelegramUid": 1,
    }
    if guest_uid:
        # Check credential presence in MongoDB without retrieving credentials.
        projection["guestEligible"] = {"$and": [
            {"$eq": ["$role", "USER"]},
            {"$eq": ["$emailVerified", False]},
            {"$eq": ["$twoFactorEnabled", False]},
            {"$eq": ["$refreshToken", []]},
            *({"$eq": [{"$type": f"${field}"}, "missing"]} for field in SIGN_IN_FIELDS),
        ]}

    def lookup():
        return list(db.users.find(
            {"email": address}, projection,
            collation=Collation("simple"),
        ).hint(index).limit(2))

    matches = lookup()
    if not matches:
        now = datetime.now(timezone.utc)
        # Only domain accounts participate in stock OpenID email fallback.
        user = {
            "_id": ObjectId(), "email": address, "emailVerified": False,
            "provider": GUEST_PROVIDER if guest_uid else "openid",
            "role": "USER", "jibreProvisioned": True,
            "username": "", "name": "Telegram guest" if guest_uid else address,
            "plugins": [], "refreshToken": [],
            "twoFactorEnabled": False, "termsAccepted": False,
            "createdAt": now, "updatedAt": now, "__v": 0,
        }
        if guest_uid:
            user["jibreTelegramUid"] = guest_uid
        try:
            db.users.insert_one(user)
        except DuplicateKeyError:
            # Another token request or native sign-in may have won the insert.
            matches = lookup()
            if not matches:
                raise
        else:
            if not guest_uid:
                return user
            # Apply the same eligibility checks to newly inserted guests.
            matches = lookup()
    if len(matches) != 1:
        raise HTTPException(409, "Ambiguous Chat owner")
    return matches[0]


def resolve_owner(email: str):
    address = normalize_email(email)
    if (address.count("@") != 1 or not all(address.split("@"))
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in address)):
        raise HTTPException(422, "Invalid email")
    guest_uid = None
    if is_telegram_address(address):
        guest_uid = address.split("@")[0]
        try:
            canonical = telegram_address(guest_uid)
        except ValueError:
            raise HTTPException(422, "Invalid email") from None
        if email != canonical:
            raise HTTPException(422, "Invalid email")
    email_index, binding_index = ensure_user_indexes()
    user = find_or_create_owner(address, email_index, guest_uid)
    tenant = user.get("tenantId")
    if (not isinstance(user["_id"], ObjectId) or user.get("email") != address
            or user.get("provider") != (GUEST_PROVIDER if guest_uid else "openid")
            or (not guest_uid and "jibreTelegramUid" in user)
            or (tenant is not None and not isinstance(tenant, ObjectId)
                and not (isinstance(tenant, str) and tenant.strip()))):
        raise HTTPException(409, "Unverified Chat owner")

    if guest_uid:
        if (user.get("jibreProvisioned") is not True or tenant is not None
                or user.get("jibreTelegramUid") != guest_uid
                or user.get("guestEligible") is not True):
            raise HTTPException(409, "Unverified Chat binding")
        account = user
    elif "openidId" not in user:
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
