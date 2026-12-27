"""Storage encoding. Consumers own the configured Fernet key."""
import hashlib
import json
import re
from typing import Any, Protocol

_TELEGRAM_SUFFIX = "@telegram.jarvis.invalid"


class Cipher(Protocol):
    def encrypt(self, data: bytes, /) -> bytes: ...
    def decrypt(self, token: bytes, /) -> bytes: ...


def digest(*parts: Any) -> str:
    encoded = json.dumps(parts, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def normalize_email(value: object) -> str:
    """An empty result must never participate in a match."""
    return value.strip().casefold() if isinstance(value, str) else ""


def ldap_uid(org: str, email: str) -> str:
    """Key a directory identity by organization and normalized address."""
    address = normalize_email(email)
    if not isinstance(org, str) or not org.strip():
        raise ValueError("Missing organization")
    if (is_telegram_address(address) or address.count("@") != 1 or not all(address.split("@"))
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in address)):
        raise ValueError("Invalid directory email")
    return digest(org, "email", address)


def telegram_uid(org: str, peer: str) -> str:
    """Key a standalone user across bots by their verified Telegram user ID."""
    if not isinstance(org, str) or not org.strip():
        raise ValueError("Missing organization")
    if not isinstance(peer, str) or not re.fullmatch(r"[1-9][0-9]*", peer):
        raise ValueError("Invalid Telegram user ID")
    return digest(org, "telegram", peer)


def telegram_address(uid: str) -> str:
    """Internal address for email-only APIs, never a delivery destination."""
    if not isinstance(uid, str) or not re.fullmatch(r"[a-f0-9]{64}", uid):
        raise ValueError("Invalid Telegram UID")
    return uid + _TELEGRAM_SUFFIX


def is_telegram_address(value: object) -> bool:
    """Reserve the entire domain regardless of the local part."""
    return normalize_email(value).endswith(_TELEGRAM_SUFFIX)


def encrypt(cipher: Cipher, value: Any) -> bytes:
    return cipher.encrypt(json.dumps(value).encode())


def decrypt(cipher: Cipher, value: bytes) -> Any:
    return json.loads(cipher.decrypt(value))
