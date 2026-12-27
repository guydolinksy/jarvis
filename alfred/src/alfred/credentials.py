"""Use only the native user vault. Do not fall back to file backends."""
import sys
from functools import cache

from keyring.errors import PasswordDeleteError

SERVICE = 'Jarvis Alfred'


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
