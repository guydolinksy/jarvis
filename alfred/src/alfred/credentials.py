"""Use only the native user vault. Do not fall back to file backends."""
import hashlib
import json
import re
import sys
from functools import cache

from keyring.errors import PasswordDeleteError

SERVICE = 'Jarvis Alfred'


def route_key(device, prefix, target, reference):
    binding = [device.key, device.origin, device.device_id, prefix, target, reference]
    return 'mcp-' + hashlib.sha256(json.dumps(binding).encode()).hexdigest()


def valid_token(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', value))


@cache
def vault():
    if sys.platform == 'win32':
        from keyring.backends.Windows import WinVaultKeyring as Backend
    elif sys.platform == 'darwin':
        from keyring.backends.macOS import Keyring as Backend
    elif sys.platform == 'linux':
        from keyring.backends.SecretService import Keyring as Backend
    else:
        raise RuntimeError('Unsupported credential store')
    return Backend()


def get(key: str) -> str | None:
    return vault().get_password(SERVICE, key)


def set(key: str, value: str) -> None:
    vault().set_password(SERVICE, key, value)


def remove(key: str) -> None:
    try:
        vault().delete_password(SERVICE, key)
    except PasswordDeleteError:
        if get(key) is not None:
            raise
