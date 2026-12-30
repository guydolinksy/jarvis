"""Trusted registration, device confirmation and local disconnection."""
import asyncio
import re
import secrets
import webbrowser
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, Field, SecretStr, ValidationError

from .... import jarvis
from ....settings import Connection


class Pair(BaseModel):
    code: SecretStr | None = Field(default=None, repr=False)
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
    raise HTTPException(422, 'Enter the HTTPS site address without a path, query or fragment. HTTP is allowed only for loopback addresses.')


class Summary(BaseModel):
    id: str = Field(min_length=1)
    renew_after: AwareDatetime | None
    credential_expires_at: AwareDatetime | None


def summary(response, item, *private, fresh=False):
    raw = response.json()
    for field in ('renew_after', 'credential_expires_at'):
        value = raw[field]
        if value is not None and (not isinstance(value, str) or 'T' not in value):
            raise ValueError('Invalid device dates')
    result = Summary.model_validate(raw)
    if (item.device_id and result.id != item.device_id) or any(v and v in result.id for v in private):
        raise ValueError('Invalid device identity')
    start, end = result.renew_after, result.credential_expires_at
    if start is None and end is None and not fresh:
        return result
    if not start or not end or start >= end or start.utcoffset() or end.utcoffset():
        raise ValueError('Invalid device dates')
    return result


def due(item):
    return bool(item.staged_ref) or not item.renew_after or item.renew_after <= datetime.now(timezone.utc)


class Pairing:
    def __init__(self, settings, lock, commit, store, read, remove, device_locks):
        self.device_locks = device_locks
        self.settings = settings
        self.lock = lock
        self.commit = commit
        self.store = store
        self.read = read
        self.remove = remove

    async def pair(self, data: Pair):
        origin = trusted_origin(data.origin)
        name = data.name.strip()
        if not name or re.search(r'[\x00-\x1f\x7f]', name):
            raise HTTPException(422, 'Enter a device name.')
        if data.code is not None:
            code = data.code.get_secret_value().replace(' ', '').replace('-', '')
            if not code.isascii() or not re.fullmatch('[A-HJ-NP-Z2-9]{20}', code.upper()):
                raise HTTPException(422, 'Enter the 20 characters from My Connections.')
            if any(code.upper() in field.replace(' ', '').replace('-', '').upper()
                   for field in (name, origin)):
                raise HTTPException(422, 'Use the pairing code only in the pairing code field.')
            return await self.redeem(origin, name, code.upper())
        try:
            issued = await jarvis.pair(origin, name)
        except (httpx.HTTPError, ValidationError):
            raise HTTPException(502, 'Could not start pairing. Check the site address.') from None
        if issued.state == issued.credential:
            raise HTTPException(502, 'Invalid browser confirmation state.')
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

    async def stage(self, ref):
        candidate = secrets.token_urlsafe(32)
        await self.store(ref, candidate)
        try:
            if await self.read(ref) != candidate:
                raise HTTPException(503, 'Cannot verify the new device credential in the OS vault.')
        except HTTPException:
            await self.remove(ref)
            raise
        return candidate

    async def redeem(self, origin, name, code):
        key = secrets.token_hex(16)
        item = Connection(origin=origin, name=name, key=key, manual_pending=True)
        async with self.device_locks[key]:
            candidate = await self.stage(key)
            try:
                async with self.lock:
                    new = self.settings().model_copy(deep=True)
                    new.connections.append(item)
                    await self.commit(new)
            except HTTPException:
                await self.remove(key)
                raise
            try:
                response = await jarvis.redeem(origin, name, code, candidate)
                if response.status_code == 404:
                    await self.detach(key)
                    raise HTTPException(404, 'Code invalid, already used or expired. Generate a new code.')
                if response.status_code in (409, 422):
                    await self.detach(key)
                    raise HTTPException(422, 'Pairing rejected. Check the device name and try again.')
                if response.status_code == 200:
                    info = summary(response, item, candidate, code, fresh=True)
                    return await self.accept(item, info)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass
            # A lost reply may follow successful redemption. Never resubmit the code.
            return await self.check(key)

    async def update(self, key, **changes):
        async with self.lock:
            new = self.settings().model_copy(deep=True)
            index = next(i for i, c in enumerate(new.connections) if c.key == key)
            item = new.connections[index].model_copy(update=changes)
            if item != new.connections[index]:
                new.connections[index] = item
                await self.commit(new)
            return item

    async def accept(self, item, info):
        await self.update(item.key, device_id=info.id, manual_pending=False,
                          active_ref=item.staged_ref or item.active_ref, staged_ref=None,
                          renew_after=info.renew_after, credential_expires_at=info.credential_expires_at)
        return {'status': 'Connected', 'credential_expires_at': info.credential_expires_at}

    async def status(self, key: str):
        self.find(key)
        async with self.device_locks[key]:
            return await self.check(key)

    async def check(self, key):
        item = self.find(key)
        origin = trusted_origin(item.origin)
        try:
            candidate = None
            if item.staged_ref:
                candidate = await self.read(item.staged_ref)
                if not candidate or not re.fullmatch(r'[A-Za-z0-9_-]{43}', candidate):
                    return {'status': 'Replacement credential missing'}
                probe = await jarvis.status(origin, candidate)
                if probe.status_code == 200:
                    return await self.accept(item, summary(probe, item, candidate, fresh=True))
                if probe.status_code != 403:
                    return {'status': 'Renewal unconfirmed'}
            token = await self.read(item.vault_key)
            if not token:
                return {'status': 'Credential missing'}
            response = await jarvis.status(origin, token)
            if response.status_code == 202 and not item.device_id and not item.manual_pending:
                return {'status': 'Pending confirmation'}
            if response.status_code == 403:
                if item.manual_pending:
                    return {'status': 'Pairing unconfirmed'}
                if item.credential_expires_at and item.credential_expires_at <= datetime.now(timezone.utc):
                    return {'status': 'Expired'}
                return {'status': 'Permission denied'}
            if response.status_code != 200:
                return {'status': 'Unavailable'}
            info = summary(response, item, token, candidate, fresh=item.manual_pending)
            if not candidate:
                connected = await self.accept(item, info)
                item = self.find(key)
                if not due(item):
                    return connected
                ref = secrets.token_hex(16)
                candidate = await self.stage(ref)
                try:
                    item = await self.update(key, staged_ref=ref)
                except HTTPException:
                    await self.remove(ref)
                    raise
            # Only retry with the same candidate after verifying the old credential.
            response = await jarvis.renew(origin, token, candidate)
            if response.status_code == 200:
                return await self.accept(item, summary(response, item, token, candidate, fresh=True))
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            pass
        if item.staged_ref:
            try:
                probe = await jarvis.status(origin, candidate)
                if probe.status_code == 200:
                    return await self.accept(item, summary(probe, item, candidate, fresh=True))
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass
            return {'status': 'Renewal unconfirmed'}
        return {'status': 'Pairing unconfirmed' if item.manual_pending else 'Unavailable'}

    async def maintain(self):
        while True:
            for item in list(self.settings().connections):
                if due(item):
                    try:
                        async with self.device_locks[item.key]:
                            if due(self.find(item.key)):
                                await self.check(item.key)
                    except HTTPException:
                        # A locked vault or unwritable settings file can recover later.
                        continue
            await asyncio.sleep(300)

    async def forget(self, key: str):
        self.find(key)
        async with self.device_locks[key]:
            await self.detach(key)
        return {'removed': True}

    async def detach(self, key):
        async with self.lock:
            self.find(key)
            old = self.settings()
            new = old.model_copy(deep=True)
            new.connections = [c for c in old.connections if c.key != key]
            if new.relay == key:
                new.relay = ''
                new.route_refs.clear()
            for schedule in new.schedules.values():
                if schedule.connection == key:
                    schedule.enabled = False
                    schedule.connection = ''
            await self.commit(new)
