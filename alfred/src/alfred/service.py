import asyncio
import secrets
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from . import credentials
from .core import Core
from .settings import PreferencesUpdate, Schedule, Settings, check_folder, save, startup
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

    def device_keys(config):
        return {key for item in config.connections for key in (item.vault_key, item.staged_ref) if key}

    def route_keys(config):
        device = next((c for c in config.connections if c.key == config.relay), None)
        return {credentials.route_key(device, prefix, config.mcp[prefix], ref)
                for prefix, ref in config.route_refs.items()}

    async def cleanup():
        config = app.state.settings
        if not config.retired_routes and not config.retired_devices:
            return
        config.retired_routes.difference_update(route_keys(config))
        config.retired_devices.difference_update(device_keys(config))
        for key in config.retired_routes | config.retired_devices:
            try:
                await vault(credentials.remove, key)
            except HTTPException:
                continue
            config.retired_routes.discard(key)
            config.retired_devices.discard(key)
        try:
            save(config)
        except OSError:
            # A committed retirement can safely be attempted again next launch.
            pass

    @asynccontextmanager
    async def lifespan(app):
        check_folder(settings.data_folder)
        save(settings)
        await cleanup()
        startup(settings.run_on_startup)
        for device in settings.connections:
            if trusted_origin(device.origin) != device.origin:
                raise ValueError('Invalid connection origin')
        await core.start()
        renewal = asyncio.create_task(pairing.maintain())
        if desktop:
            desktop.attach(core, asyncio.get_running_loop())
        try:
            yield
        finally:
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
            await core.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # Validation details can contain the entire submitted settings object.
        return JSONResponse({'detail': 'Check the supplied fields and try again.'}, status_code=422)

    @app.get('/')
    def page():
        return FileResponse(Path(__file__).with_name('index.html'), headers={
            'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
            'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                                       "style-src 'unsafe-inline'; script-src 'unsafe-inline'"})

    @app.get('/settings')
    async def current():
        config = app.state.settings
        hidden = {'route_refs': True, 'retired_routes': True, 'retired_devices': True,
                  'connections': {'__all__': {'active_ref', 'staged_ref', 'manual_pending'}}}
        return dict(settings=config.model_dump(exclude=hidden),
                    configured_routes=list(config.route_refs),
                    cleanup_pending=bool(config.retired_routes or config.retired_devices),
                    watching=core.watcher.status, running_port=port,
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
        old = app.state.settings
        new.retired_routes = (old.retired_routes | route_keys(old)) - route_keys(new)
        new.retired_devices = (old.retired_devices | device_keys(old)) - device_keys(new)
        try:
            save(new)
        except OSError:
            raise HTTPException(500, 'Cannot write config.json beside Alfred.') from None
        app.state.settings = new
        try:
            await core.configure(new)
        finally:
            await cleanup()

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
    async def change(data: PreferencesUpdate):
        async with lock:
            old = app.state.settings
            paired = {c.key for c in old.connections if c.device_id}
            if data.relay and data.relay not in paired:
                raise HTTPException(422, 'Select a confirmed connection.')
            if any(int(t.split('/')[0] or 0) in {port, data.port} for t in data.mcp.values()):
                raise HTTPException(422, 'Choose a tool port different from the control port.')
            if any(not Path(path).is_absolute() for path in data.watched_paths):
                raise HTTPException(422, 'Use absolute file and directory paths.')
            if data.route_tokens.keys() - data.mcp.keys():
                raise HTTPException(422, 'Choose an existing MCP prefix.')
            new = Settings(**data.model_dump(exclude={'route_tokens'}), connections=old.connections,
                           schedules=old.schedules)
            pending = {}
            for prefix, target in new.mcp.items():
                if prefix not in data.route_tokens:
                    if prefix in old.route_refs:
                        if old.relay != new.relay or old.mcp[prefix] != target:
                            raise HTTPException(422, 'Replace or remove the token for each changed route.')
                        new.route_refs[prefix] = old.route_refs[prefix]
                    continue
                secret = data.route_tokens[prefix]
                if secret is None:
                    continue
                if not new.relay or not credentials.valid_token(secret.get_secret_value()):
                    raise HTTPException(422, 'Select a paired account and enter a valid bearer token.')
                ref = secrets.token_hex(16)
                new.route_refs[prefix] = ref
                pending[credentials.route_key(pairing.find(new.relay), prefix, target, ref)] = secret
            startup_changed = False
            try:
                check_folder(data.data_folder)
                if pending:
                    # Until the final config swap, a crash must leave only disposable
                    # references to the new credentials and keep the old routes active.
                    old.retired_routes.update(pending)
                    try:
                        save(old)
                    except OSError:
                        old.retired_routes.difference_update(pending)
                        raise HTTPException(500, 'Cannot write config.json beside Alfred.') from None
                for key, secret in pending.items():
                    await vault(credentials.set, key, secret.get_secret_value())
                if old.run_on_startup != data.run_on_startup:
                    startup(data.run_on_startup)
                    startup_changed = True
                await commit(new)
            except (OSError, ValueError):
                raise HTTPException(422, 'Check folder permissions and login settings.') from None
            finally:
                if app.state.settings is not new:
                    await cleanup()
                    if startup_changed:
                        startup(old.run_on_startup)
            return await current()

    pairing = Pairing(lambda: app.state.settings, lock, commit,
                      partial(vault, credentials.set), partial(vault, credentials.get),
                      partial(vault, credentials.remove), core.device_locks)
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
