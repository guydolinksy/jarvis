"""Trusted desktop host for workflow scheduling, device credentials and menus."""
import asyncio
import calendar
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from . import credentials
from .settings import Schedule
from .skills.collection.scripts.collector import Pull, Queue
from .skills.upload.scripts.batch import upload
from .skills.relay.scripts.route import serve
from .watcher import Watcher


@dataclass(frozen=True)
class Action:
    key: str
    label: str
    enabled: bool = True


@dataclass(frozen=True)
class Menu:
    name: str
    status: str
    actions: tuple[Action, ...] = ()


class Integration(Protocol):
    key: str

    def menu(self) -> Menu: ...
    async def action(self, key: str) -> None: ...
    async def pull(self, queue: 'Pull') -> None: ...
    async def close(self) -> None: ...


def windows():
    now = datetime.now(timezone.utc)
    year, month = (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
    prior = now.replace(year=year, month=month, day=min(now.day, calendar.monthrange(year, month)[1]))
    return {'1h': now.timestamp()-3600, '1d': now.timestamp()-86400,
            '1w': now.timestamp()-604800, '1m': prior.timestamp()}


class Core:
    def __init__(self, settings, integrations):
        self.settings = settings
        self.root = settings.data_folder
        self.port = settings.port
        self.watcher = Watcher(settings.watched_paths)
        self.relay_task = None
        self.relay_config = None
        self.relay_status = 'Off'
        self.parts = {}
        self.queues = {}
        self.tasks = {}
        self.errors = {}
        self.locks = {}
        for part in integrations:
            if not re.fullmatch('[a-z][a-z0-9_-]{0,63}', part.key) or part.key in self.parts:
                raise ValueError('Invalid or duplicate integration')
            self.parts[part.key] = part
            self.queues[part.key] = Queue(self.root, part.key)
            self.locks[part.key] = asyncio.Lock()

    def menu(self, key):
        try:
            return self.parts[key].menu()
        except Exception:
            return Menu(key, 'Status unavailable')

    async def action(self, key, choice):
        async with self.locks[key]:
            if not any(a.key == choice and a.enabled for a in self.menu(key).actions):
                raise ValueError()
            await self.parts[key].action(choice)

    async def start(self):
        self.watcher.thread.start()
        await self.configure(self.settings)

    async def configure(self, settings):
        if settings.watched_paths != self.settings.watched_paths:
            self.watcher.update(settings.watched_paths)
        self.settings = settings
        for key in self.parts:
            if key not in self.tasks:
                self.tasks[key] = asyncio.create_task(self.run(key))

        device = next((c for c in settings.connections if c.key == settings.relay and c.device_id), None)
        if self.relay_config != (device, settings.mcp):
            await self.stop_relay()
            self.relay_config = device, settings.mcp
            if device:
                self.relay_task = asyncio.create_task(self.relay(device, settings.mcp))

    async def stop_relay(self):
        if self.relay_task:
            self.relay_task.cancel()
            await asyncio.gather(self.relay_task, return_exceptions=True)
            self.relay_task = None
        self.relay_status = 'Off'

    async def credential(self, device):
        token = await asyncio.to_thread(credentials.get, device.key)
        if not token:
            raise ValueError('Missing credential')
        return token

    async def relay(self, device, routes):
        delay = 1

        def ready():
            nonlocal delay
            delay = 1
            self.relay_status = 'Connected'

        while True:
            self.relay_status = 'Connecting'
            try:
                await serve(device.origin, await self.credential(device), routes, self.port, ready)
            except Exception:
                self.relay_status = 'Offline · reconnecting'
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

    async def send_pending(self, key, config, device, transcript):
        queue = self.queues[key]
        if not queue.has_pending(device.key, transcript):
            return
        token = await self.credential(device)
        # Settings may have changed while the OS vault was unlocked.
        if self.settings.schedules.get(key) == config:
            await upload(queue, device.key, device.origin, token, transcript)

    async def run(self, key):
        previous = None
        due = 0
        queue = self.queues[key]
        while True:
            config = self.settings.schedules.get(key, Schedule())
            device = next((d for d in self.settings.connections
                           if d.device_id and d.key == config.connection), None)
            if config != previous:
                previous, due = config, 0
                self.errors.pop(key, None)
            if config.enabled and device:
                if time.monotonic() >= due:
                    try:
                        async with self.locks[key]:
                            if self.settings.schedules.get(key) == config:
                                await self.parts[key].pull(Pull(queue, device.key))
                        self.errors.pop(key, None)
                    except Exception:
                        self.errors[key] = 'Collection failed'
                    due = time.monotonic() + config.interval
                for transcript in (False, True):
                    if self.settings.schedules.get(key) != config:
                        break
                    try:
                        await self.send_pending(key, config, device, transcript)
                    except Exception:
                        self.errors[key] = 'Check uploads and connection'
            await asyncio.sleep(2)

    def snapshot(self):
        stats = {}
        for label, since in windows().items():
            totals = dict(uploaded=0, failed=0, pending=0, uncertain=0)
            for q in self.queues.values():
                for state, n in q.counts(since).items():
                    totals['pending' if state == 'sending' else state] += n
            stats[label] = totals
        return dict(stats=stats, components=[
            dict(key=k, menu=self.menu(k), error=self.errors.get(k), counts=self.queues[k].counts(),
                 schedule=self.settings.schedules.get(k, Schedule())) for k in self.parts])

    async def stop(self):
        await self.stop_relay()
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
        await asyncio.gather(*(p.close() for p in self.parts.values()), return_exceptions=True)
        for queue in self.queues.values():
            queue.guard.close()
        await asyncio.to_thread(self.watcher.stop)
