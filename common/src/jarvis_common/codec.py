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


def encrypt(cipher: Cipher, value: Any) -> bytes:
    return cipher.encrypt(json.dumps(value).encode())


def decrypt(cipher: Cipher, value: bytes) -> Any:
    return json.loads(cipher.decrypt(value))
