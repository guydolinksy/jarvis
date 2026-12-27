"""Run on a native builder in a clean, disposable source tree."""
import os
import re
import shutil
import subprocess
import sys
import venv
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
version, = sys.argv[1:]
if not re.fullmatch(r'[0-9A-Za-z][0-9A-Za-z.+_-]*', version):
    raise SystemExit('Invalid release version')
(root / 'out').mkdir()
venv.EnvBuilder(with_pip=True).create(root / 'env')
python = root / ('env/Scripts/python.exe' if sys.platform == 'win32' else 'env/bin/python')


def run(*args):
    subprocess.run(args, check=True)


run(python, '-m', 'pip', 'install', '-r', 'requirements.txt', 'pyinstaller>=6.11,<7')
flags = ['--name', 'Alfred', '--add-data', 'src/alfred/index.html:alfred',
         '--hidden-import', 'uvicorn.protocols.http.h11_impl',
         '--hidden-import', 'uvicorn.loops.asyncio', '--hidden-import', 'uvicorn.lifespan.on']
# PyInstaller follows the host's static Python imports. Include the paired policies too.
for workflow in ('monitor', 'collection', 'upload', 'relay', 'pairing'):
    directory = f'alfred/skills/{workflow}'
    flags += ['--add-data', f'src/{directory}/SKILL.md:{directory}']
if sys.platform == 'darwin':
    flags += ['--hidden-import', 'pystray._darwin', '--windowed', '--onedir', '--osx-bundle-identifier', 'com.jarvis.alfred']
elif sys.platform == 'win32':
    flags += ['--hidden-import', 'pystray._win32', '--windowed', '--onefile']
elif sys.platform == 'linux':
    flags += ['--onefile']
else:
    raise SystemExit('Unsupported builder')
run(python, '-m', 'PyInstaller', *flags, 'src/main.py')
if sys.platform == 'darwin':
    image = root / 'image'
    image.mkdir()
    shutil.move('dist/Alfred.app', image / 'Alfred.app')
    (image / 'Applications').symlink_to('/Applications', target_is_directory=True)
    run('hdiutil', 'create', '-volname', 'Alfred ' + version, '-srcfolder', image,
        '-format', 'UDZO', 'out/Alfred.dmg')
elif sys.platform == 'win32':
    run('ISCC.exe', '/DRelease=' + version, '/O' + str(root / 'out'), 'packaging/setup.iss')
else:
    shutil.move('dist/Alfred', 'out/alfred-linux')
