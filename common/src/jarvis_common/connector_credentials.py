"""Encrypt dedicated connector service credentials for MongoDB."""

import base64
import json

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .mongo import ConnectorCredential


def _cipher(platform: str, credential_id: str, bearer: str) -> Fernet:
    if not all(isinstance(v, str) and v.strip() for v in (platform, credential_id, bearer)):
        raise ValueError("Missing connector credential context")
    info = json.dumps(["jarvis.connector_credentials.v1", platform, credential_id],
                      separators=(",", ":")).encode()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(
        bearer.encode()
    )
    return Fernet(base64.urlsafe_b64encode(key))


def seal(platform: str, credential_id: str, bearer: str, secret: str) -> ConnectorCredential:
    if not isinstance(secret, str) or not secret.strip():
        raise ValueError("Missing connector secret")
    cipher = _cipher(platform, credential_id, bearer)
    return ConnectorCredential(_id=credential_id, ciphertext=cipher.encrypt(secret.encode()))


def open_credential(
    platform: str, credential_id: str, bearer: str, document: ConnectorCredential | None
) -> str:
    if not isinstance(document, dict) or document.get("_id") != credential_id:
        raise ValueError("Missing or mismatched connector credential")
    ciphertext = document.get("ciphertext")
    if not isinstance(ciphertext, bytes):
        raise ValueError("Invalid connector ciphertext")
    cipher = _cipher(platform, credential_id, bearer)
    try:
        secret = cipher.decrypt(ciphertext).decode()
    except (InvalidToken, UnicodeDecodeError):
        raise ValueError("Invalid connector credential") from None
    if not secret.strip():
        raise ValueError("Missing connector secret")
    return secret
