import asyncio
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from . import credentials
from .core import Core
from .settings import Preferences, Schedule, Settings, check_folder, save, startup
from .skills.pairing.scripts.device import Pairing, trusted_origin


async def vault(action, *args):
    try:
        return await asyncio.to_thread(action, *args)
    except Exception:
        raise HTTPException(503, 'Unlock the operating system credential store and try again.') from None


def create(settings: Settings, integrations=(), desktop=None):
    port = settings.port
    lock = asyncio.Lock()
    core = Core(settings, integrations)

    @asynccontextmanager
    async def lifespan(app):
        check_folder(settings.data_folder)
        save(settings)
        startup(settings.run_on_startup)
        for device in settings.connections:
            if trusted_origin(device.origin) != device.origin:
                raise ValueError('Invalid connection origin')
        await core.start()
        if desktop:
            desktop.attach(core, asyncio.get_running_loop())
        try:
            yield
        finally:
            await core.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings

    @app.get('/')
    def page():
        return FileResponse(Path(__file__).with_name('index.html'), headers={
            'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
            'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                                       "style-src 'unsafe-inline'; script-src 'unsafe-inline'"})

    @app.get('/settings')
    async def current():
        return dict(settings=app.state.settings, watching=core.watcher.status, running_port=port,
                    relay_status=core.relay_status, active_folder=core.root, **core.snapshot())

    @app.post('/components/{key}/actions/{choice}')
    async def run_action(key: str, choice: str):
        if key not in core.parts:
            raise HTTPException(404, 'Unknown component.')
        try:
            await core.action(key, choice)
        except Exception:
            raise HTTPException(409, 'Action unavailable. Check the integration status.') from None
        return await current()

    @app.post('/components/{key}/retry')
    async def retry(key: str):
        schedule = app.state.settings.schedules.get(key)
        if key not in core.parts or not schedule or not schedule.enabled:
            raise HTTPException(409, 'Enable this component first.')
        core.queues[key].retry(schedule.connection)
        return await current()

    async def commit(new):
        try:
            save(new)
        except OSError:
            raise HTTPException(500, 'Cannot write config.json beside Alfred.') from None
        app.state.settings = new
        await core.configure(new)

    @app.put('/components/{key}/schedule')
    async def schedule(key: str, data: Schedule):
        async with lock:
            if key not in core.parts:
                raise HTTPException(404, 'Unknown component.')
            if data.enabled and not pairing.find(data.connection).device_id:
                raise HTTPException(422, 'Choose a confirmed device.')
            new = app.state.settings.model_copy(deep=True)
            new.schedules[key] = data
            await commit(new)
            return await current()

    @app.put('/settings')
    async def change(data: Preferences):
        async with lock:
            old = app.state.settings
            paired = {c.key for c in old.connections if c.device_id}
            if data.relay and data.relay not in paired:
                raise HTTPException(422, 'Select a confirmed Jarvis connection.')
            if any(t.split('/')[0] in {str(port), str(data.port)} for t in data.mcp.values()):
                raise HTTPException(422, 'Choose a tool port different from the control port.')
            if any(not Path(path).is_absolute() for path in data.watched_paths):
                raise HTTPException(422, 'Use absolute file and directory paths.')
            try:
                check_folder(data.data_folder)
                if old.run_on_startup != data.run_on_startup:
                    startup(data.run_on_startup)
                try:
                    await commit(Settings(**data.model_dump(), connections=old.connections,
                                          schedules=old.schedules))
                except HTTPException:
                    if old.run_on_startup != data.run_on_startup:
                        startup(old.run_on_startup)
                    raise
            except (OSError, ValueError):
                raise HTTPException(422, 'Check folder permissions and login settings.') from None
            return await current()

    pairing = Pairing(lambda: app.state.settings, lock, commit,
                      partial(vault, credentials.set), partial(vault, credentials.get),
                      partial(vault, credentials.remove))
    app.post('/pair')(pairing.pair)
    app.post('/connections/{key}/status')(pairing.status)
    app.delete('/connections/{key}')(pairing.forget)

    return Dispatch(app, port)


class Dispatch:
    def __init__(self, control, port):
        self.control = control
        self.host = f'127.0.0.1:{port}'
        self.origin = 'http://' + self.host

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'lifespan':
            return await self.control(scope, receive, send)
        if scope['type'] != 'http':
            return await send({'type': 'websocket.close'})
        request = Request(scope)
        if (not scope.get('client') or scope['client'][0] != '127.0.0.1'
                or not scope.get('server') or scope['server'][0] != '127.0.0.1'
                or request.headers.get('host') != self.host
                or request.headers.get('origin', self.origin) != self.origin
                or (scope['method'] != 'GET' and request.headers.get('x-alfred') != 'local')):
            return await PlainTextResponse('Not found', 404)(scope, receive, send)
        return await self.control(scope, receive, send)
