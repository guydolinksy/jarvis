"""Storage encoding. Consumers own the configured Fernet key."""
import hashlib
import json
from typing import Any, Protocol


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
    if (address.count("@") != 1 or not all(address.split("@"))
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in address)):
        raise ValueError("Invalid directory email")
    return digest(org, "email", address)


def encrypt(cipher: Cipher, value: Any) -> bytes:
    return cipher.encrypt(json.dumps(value).encode())


def decrypt(cipher: Cipher, value: bytes) -> Any:
    return json.loads(cipher.decrypt(value))
