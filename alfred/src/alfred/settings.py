import re
import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, field_validator

FROZEN = getattr(sys, 'frozen', False)
ENTRY = Path(sys.executable).resolve() if FROZEN else Path(__file__).resolve().parents[1] / 'main.py'
CONFIG = ENTRY.with_name('config.json')


class Schedule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool = False
    connection: str = ''
    interval: int = Field(default=300, ge=10, le=86400)


class Preferences(BaseModel):
    model_config = ConfigDict(extra='forbid')
    port: int = Field(default=8765, ge=1, le=65535)
    data_folder: Path = Path.home() / '.alfred'
    run_on_startup: bool = False
    watched_paths: list[str] = []
    mcp: dict[str, str] = Field(default_factory=dict, max_length=128)
    relay: str = ''

    @field_validator('mcp')
    @classmethod
    def validate_routes(cls, routes):
        for prefix, target in routes.items():
            port, _, path = target.partition('/')
            if (not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}', prefix)
                    or not target or target.startswith('//')
                    or (port and (not re.fullmatch('[0-9]{1,5}', port) or not 1 <= int(port) <= 65535))
                    or not re.fullmatch('[a-zA-Z0-9_./~-]*', path)
                    or set(path.split('/')) & {'.', '..'}):
                raise ValueError('Invalid local route')
        return routes


class PreferencesUpdate(Preferences):
    route_tokens: dict[str, SecretStr | None] = Field(default_factory=dict, repr=False)


class Connection(BaseModel):
    origin: str
    name: str
    key: str
    device_id: str | None = None
    active_ref: str | None = None
    staged_ref: str | None = None
    manual_pending: bool = False
    renew_after: AwareDatetime | None = None
    credential_expires_at: AwareDatetime | None = None

    @property
    def vault_key(self):
        return self.active_ref or self.key


class Settings(Preferences):
    schedules: dict[str, Schedule] = {}
    connections: list[Connection] = []
    route_refs: dict[str, Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]] = {}
    retired_routes: set[Annotated[str, Field(pattern=r'^mcp-[0-9a-f]{64}$')]] = set()
    retired_devices: set[Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]] = set()


def load() -> Settings:
    return Settings.model_validate_json(CONFIG.read_bytes()) if CONFIG.exists() else Settings()


def write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def save(settings: Settings):
    write(CONFIG, settings.model_dump_json(indent=2).encode())


def check_folder(folder: Path):
    if not folder.is_absolute():
        raise ValueError('Absolute data folder required')
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder) as handle:
        handle.write(b'alfred')
        handle.flush()


def startup(enabled: bool):
    args = ([] if FROZEN else [sys.executable]) + [str(ENTRY), '--background']
    if sys.platform == 'win32':
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                              r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
            if enabled:
                winreg.SetValueEx(key, 'JarvisAlfred', 0, winreg.REG_SZ, subprocess.list2cmdline(args))
            else:
                try:
                    winreg.DeleteValue(key, 'JarvisAlfred')
                except FileNotFoundError:
                    pass
        return
    if sys.platform == 'darwin':
        label = 'com.jarvis.alfred'
        path = Path.home() / 'Library/LaunchAgents' / (label + '.plist')
        data = plistlib.dumps(dict(Label=label, ProgramArguments=args, RunAtLoad=True))
    else:
        root = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
        path = root / 'autostart/jarvis-alfred.desktop'
        def quote(value):
            for char in ('\\', '"', '`', '$'):
                value = value.replace(char, '\\' + char)
            return '"' + value.replace('\\', '\\\\').replace('%', '%%') + '"'
        command = ' '.join(map(quote, args))
        data = f'[Desktop Entry]\nType=Application\nName=Alfred\nExec={command}\n'.encode()
    if enabled:
        write(path, data)
    else:
        path.unlink(missing_ok=True)
