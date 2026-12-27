"""Encrypt connector service and personal credentials for MongoDB."""

import base64
import json

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .mongo import ConnectorCredential


def _cipher(platform: str, credential_id: str, credential_key: str) -> Fernet:
    if not all(isinstance(v, str) and v.strip() for v in (platform, credential_id, credential_key)):
        raise ValueError("Missing connector credential context")
    if not credential_key.isascii() or len(credential_key) < 32:
        raise ValueError("Connector credential key needs at least 32 ASCII characters")
    info = json.dumps(["jarvis.connector_credentials.v1", platform, credential_id],
                      separators=(",", ":")).encode()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(
        credential_key.encode()
    )
    return Fernet(base64.urlsafe_b64encode(key))


def seal(platform: str, credential_id: str, credential_key: str, secret: str) -> ConnectorCredential:
    if not isinstance(secret, str) or not secret.strip():
        raise ValueError("Missing connector secret")
    cipher = _cipher(platform, credential_id, credential_key)
    return ConnectorCredential(_id=credential_id, ciphertext=cipher.encrypt(secret.encode()))


def open_credential(
    platform: str, credential_id: str, credential_key: str, document: ConnectorCredential | None
) -> str:
    if not isinstance(document, dict) or document.get("_id") != credential_id:
        raise ValueError("Missing or mismatched connector credential")
    ciphertext = document.get("ciphertext")
    if not isinstance(ciphertext, bytes):
        raise ValueError("Invalid connector ciphertext")
    cipher = _cipher(platform, credential_id, credential_key)
    try:
        secret = cipher.decrypt(ciphertext).decode()
    except (InvalidToken, UnicodeDecodeError):
        raise ValueError("Invalid connector credential") from None
    if not secret.strip():
        raise ValueError("Missing connector secret")
    return secret
