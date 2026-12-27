import os
import shutil
import subprocess
import sys
import tempfile
import webbrowser
from pathlib import Path

import uvicorn

from alfred.desktop import Desktop
from alfred.service import create
from alfred.settings import ENTRY, FROZEN, load


def install_linux():
    target = Path.home() / '.local/bin/alfred'
    if ENTRY != target:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as stage:
            copy = Path(stage) / 'alfred'
            shutil.copyfile(ENTRY, copy)
            copy.chmod(0o755)
            copy.replace(target)
    elif '--serve' in sys.argv or '--background' in sys.argv:
        return
    subprocess.Popen([str(target), '--serve', *sys.argv[1:]], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1'))
    raise SystemExit(0)


class DesktopServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started and '--background' not in sys.argv:
            webbrowser.open(f'http://127.0.0.1:{self.config.port}/')


if __name__ == '__main__':
    if FROZEN and sys.platform == 'linux':
        install_linux()
    settings = load()
    desktop = Desktop(settings.port)
    app = create(settings, integrations=(), desktop=desktop)
    server = DesktopServer(uvicorn.Config(app, host='127.0.0.1', port=settings.port,
                                          proxy_headers=False, access_log=False, log_config=None,
                                          ws='none', loop='asyncio', http='h11', server_header=False,
                                          date_header=False, interface='asgi3'))
    desktop.run(server)
