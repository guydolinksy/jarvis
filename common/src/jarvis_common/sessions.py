"""Trusted connector orchestration. Only the Mongo client is cached."""

import asyncio
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache
from http.client import HTTPConnection
from urllib.parse import urlsplit

from pymongo import MongoClient

from .connector_credentials import open_credential

__all__ = ["claim_credentials", "personal_resolver", "service_credential", "service_credential_async"]


def _unique_object(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError


def strict_json(raw: str) -> object:
    return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)


def _credential_id(origin, platform: str, binding: dict) -> str:
    connection = HTTPConnection(origin.hostname, origin.port, timeout=10)
    try:
        connection.request("POST", f"/api/v1/workers/{platform}/personal",
                           json.dumps(binding).encode(), {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status in (401, 403, 404, 204):
            raise PermissionError
        if response.status != 200:
            raise ConnectionError
        body = response.read(4097)
        if len(body) > 4096:
            raise PermissionError
        result = strict_json(body.decode())
        if not isinstance(result, dict) or result.keys() != {"credential_id"}:
            raise PermissionError
        value = result["credential_id"]
        if not isinstance(value, str) or not value.strip():
            raise PermissionError
        return value
    finally:
        connection.close()


@cache
def _mongo() -> MongoClient:
    return MongoClient(os.environ["MONGO_URL"], tz_aware=True, timeoutMS=10000, connect=False)


def _open_grant(platform: str, credential_id: str, *, service: bool,
                uid: str | None = None) -> tuple[str, datetime]:
    if not isinstance(credential_id, str) or not credential_id.strip():
        raise PermissionError
    row = _mongo().jarvis.connector_credentials.find_one({"_id": credential_id})
    if not row:
        raise PermissionError
    if service:
        if "uid" in row:
            raise PermissionError
    else:
        if any(not isinstance(row.get(k), str) or not row[k].strip() for k in ("org", "uid")):
            raise PermissionError
        if uid is not None and row["uid"] != uid:
            raise PermissionError
    expires = row.get("expires_at")
    if not isinstance(expires, datetime) or expires.tzinfo is None or expires <= datetime.now(UTC):
        raise PermissionError
    raw = open_credential(platform, credential_id, os.environ["CREDENTIAL_KEY"], row)
    if expires <= datetime.now(UTC):
        raise PermissionError
    return raw, expires


def service_credential(platform: str, credential_id: str) -> str:
    """Open a fresh BE service grant when establishing a protocol session."""
    try:
        raw, _ = _open_grant(platform, credential_id, service=True)
        return raw
    except Exception:
        raise ValueError("Service credential unavailable") from None


async def service_credential_async(platform: str, credential_id: str) -> str:
    """Perform the blocking grant lookup outside the protocol event loop."""
    return await asyncio.to_thread(service_credential, platform, credential_id)


def _temporary(platform: str, credential_id: str, uid: str | None = None) -> dict:
    raw, expires = _open_grant(platform, credential_id, service=False, uid=uid)
    data = strict_json(raw)
    if (not isinstance(data, dict) or not isinstance(data.get("credentials"), dict)
            or not data["credentials"] or expires <= datetime.now(UTC)):
        raise PermissionError
    return data


def claim_credentials(platform: str, job: dict) -> dict:
    """Resolve only the short-lived secret for this exact worker job."""
    try:
        job_id = job.get("job_id")
        if not isinstance(job_id, str) or not job_id.strip():
            raise PermissionError
        # Outbound SMTP jobs omit user_id. Mining jobs carry the owner.
        uid = job.get("user_id")
        if "user_id" in job or platform != "email":
            if not isinstance(uid, str) or not uid.strip():
                raise PermissionError
        data = _temporary(platform, job["credential_id"], uid)
        if data.keys() != {"job_id", "credentials"} or data["job_id"] != job_id:
            raise PermissionError
        credentials = data["credentials"]
        if platform == "email" and (credentials.keys() != {"password"}
                                    or not isinstance(credentials["password"], str)
                                    or not credentials["password"]):
            raise PermissionError
        return credentials
    except Exception:
        raise ValueError("Worker credentials unavailable") from None


def personal_resolver(platform: str) -> Callable[[dict], None]:
    origin = urlsplit(os.environ["JARVIS_URL"])
    if (origin.scheme != "http" or not origin.hostname or origin.username is not None
            or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise ValueError("Expected a private HTTP origin for JARVIS_URL")
    key = os.environ["CREDENTIAL_KEY"]
    if not key.strip() or not key.isascii() or len(key) < 32:
        raise ValueError("Invalid CREDENTIAL_KEY")

    def resolve(payload: dict) -> None:
        binding = {k: payload[k] for k in ("user_id", "config_id", "channel", "as", "at")}
        credential_id = _credential_id(origin, platform, binding)
        data = _temporary(platform, credential_id, binding["user_id"])
        if (data.keys() != binding.keys() | {"allow_send", "config", "credentials"}
                or data.get("allow_send") is not True
                or any(data.get(k) != v for k, v in binding.items())
                or not isinstance(data.get("config"), dict)):
            raise PermissionError
        payload.update(config=data["config"], credentials=data["credentials"], allow_send=True)

    return resolve
