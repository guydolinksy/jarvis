"""Native menus consume immutable snapshots from the service loop."""
import asyncio
import sys
import threading
import webbrowser


class Desktop:
    def __init__(self, port):
        self.url = f'http://127.0.0.1:{port}/'
        self.menus = ()
        self.icon = None
        self.linux = None
        self.server = None

    def attach(self, core, loop):
        self.core, self.loop = core, loop
        self.refresh()
        if sys.platform == 'linux':
            self.indicator = loop.create_task(self.register())

    async def register(self):
        try:
            from .indicator import register
            self.linux = await register(self)
        except Exception:
            # A headless session, missing session bus or unsupported shell is fine.
            self.linux = None

    @property
    def title(self):
        return ' · '.join(['Alfred', *(f'{m.name} — {m.status}' for _, m in self.menus)])

    def native(self, callback):
        if sys.platform == 'darwin':
            from PyObjCTools.AppHelper import callAfter
            callAfter(callback)
        else:
            callback()

    def update_icon(self):
        if self.icon:
            self.icon.title = self.title[:120]
            self.icon.update_menu()

    def refresh(self):
        menus = tuple((k, self.core.menu(k)) for k in self.core.parts)
        if menus != self.menus:
            self.menus = menus
            if self.icon:
                self.native(self.update_icon)
            if self.linux:
                self.linux.refresh()
        self.loop.call_later(2, self.refresh)

    def open(self):
        threading.Thread(target=webbrowser.open, args=(self.url,), daemon=True).start()

    def quit(self):
        self.server.should_exit = True

    def dispatch(self, key, action):
        async def invoke():
            try:
                await self.core.action(key, action)
            except Exception:
                self.open()
        asyncio.run_coroutine_threadsafe(invoke(), self.loop)

    def run(self, server):
        self.server = server
        if sys.platform == 'linux':
            server.run()
            return
        try:
            import pystray
            from PIL import Image, ImageDraw
            item, menu = pystray.MenuItem, pystray.Menu

            def handler(key, choice):
                def invoke(icon, entry):
                    self.dispatch(key, choice)
                return invoke

            def entries():
                yield item('Open Alfred', lambda: self.open(), default=True)
                for key, info in self.menus:
                    children = [item(info.status, None, enabled=False)]
                    children.extend(item(a.label, handler(key, a.key), enabled=a.enabled)
                                    for a in info.actions)
                    yield item(f'{info.name} — {info.status}', menu(*children))
                yield item('Quit Alfred', lambda: self.quit())

            image = Image.new('RGBA', (64, 64))
            draw = ImageDraw.Draw(image)
            draw.rounded_rectangle((2, 2, 62, 62), 16, fill='#096959')
            draw.line([(15, 49), (32, 14), (49, 49)], fill='white', width=7)
            draw.line([(21, 38), (43, 38)], fill='white', width=6)
            self.icon = pystray.Icon('Alfred', image, 'Alfred', menu(entries))
        except Exception:
            server.run()
            return

        def serve():
            try:
                server.run()
            finally:
                if self.icon:
                    self.native(self.icon.stop)

        worker = threading.Thread(target=serve)

        def ready(icon):
            def show():
                icon.visible = True
            worker.start()
            self.native(show)

        try:
            self.icon.run(setup=ready)
        except Exception:
            self.icon = None
        finally:
            if worker.ident is None:
                server.run()
            else:
                worker.join()
