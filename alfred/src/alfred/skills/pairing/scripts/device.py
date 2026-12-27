"""Trusted registration, device confirmation and local disconnection."""
import asyncio
import secrets
import webbrowser
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from .... import jarvis
from ....settings import Connection


class Pair(BaseModel):
    origin: str
    name: str = Field(min_length=1, max_length=128)


def trusted_origin(value):
    try:
        parts = urlsplit(value)
        if (parts.hostname and not parts.username and not parts.password and '@' not in parts.netloc
                and parts.path in ('', '/') and not parts.query and not parts.fragment
                and (parts.scheme == 'https' or (parts.scheme == 'http' and
                     parts.hostname in ('localhost', '127.0.0.1', '::1')))):
            return str(httpx.URL(value)).rstrip('/')
    except (ValueError, httpx.InvalidURL):
        pass
    raise HTTPException(422, 'Enter a Jarvis HTTPS origin or an HTTP loopback origin.')


class Pairing:
    def __init__(self, settings, lock, commit, store, read, remove):
        self.settings = settings
        self.lock = lock
        self.commit = commit
        self.store = store
        self.read = read
        self.remove = remove

    async def pair(self, data: Pair):
        origin = trusted_origin(data.origin)
        name = data.name.strip()
        if not name:
            raise HTTPException(422, 'Enter a device name.')
        try:
            issued = await jarvis.pair(origin, name)
        except (httpx.HTTPError, ValidationError):
            raise HTTPException(502, 'Could not start pairing. Check the Jarvis origin.') from None
        key = secrets.token_hex(16)
        connection = Connection(origin=origin, name=name, key=key)
        await self.store(key, issued.credential)
        async with self.lock:
            old = self.settings()
            try:
                await self.commit(old.model_copy(update={'connections': [*old.connections, connection]}))
            except HTTPException:
                await self.remove(key)
                raise
        url = f'{origin}/?alfred_state={issued.state}#connections'
        try:
            opened = await asyncio.to_thread(webbrowser.open, url)
        except Exception:
            opened = False
        if not opened:
            raise HTTPException(503, 'Browser did not open. Forget the pending connection and try again.')
        return {'expires_in': issued.expires_in}

    def find(self, key):
        for item in self.settings().connections:
            if item.key == key:
                return item
        raise HTTPException(404, 'Unknown connection.')

    async def status(self, key: str):
        connection = self.find(key)
        token = await self.read(key)
        if not token:
            return {'status': 'Credential missing'}
        try:
            response = await jarvis.status(trusted_origin(connection.origin), token)
            if response.status_code == 202:
                return {'status': 'Pending confirmation'}
            if response.status_code == 403:
                return {'status': 'Permission denied'}
            if response.status_code != 200:
                return {'status': 'Unavailable'}
            device = response.json()
            if not isinstance(device['id'], str) or not device['id']:
                return {'status': 'Unavailable'}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return {'status': 'Unavailable'}
        async with self.lock:
            item = self.find(key)
            if item.device_id and item.device_id != device['id']:
                return {'status': 'Permission denied'}
            if not item.device_id:
                new = self.settings().model_copy(deep=True)
                next(c for c in new.connections if c.key == key).device_id = device['id']
                await self.commit(new)
        return {'status': 'Connected'}

    async def forget(self, key: str):
        async with self.lock:
            self.find(key)
            old = self.settings()
            new = old.model_copy(deep=True)
            new.connections = [c for c in old.connections if c.key != key]
            if new.relay == key:
                new.relay = ''
            for schedule in new.schedules.values():
                if schedule.connection == key:
                    schedule.enabled = False
                    schedule.connection = ''
            await self.commit(new)
            await self.remove(key)
        return {'removed': True}
