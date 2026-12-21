"""Restart one local Python service when its source or shared code changes."""
import signal
import subprocess
import sys
import time
from pathlib import Path


def snapshot():
    return {path: path.read_bytes() for root in (Path.cwd(), Path('/shared'))
            for path in root.rglob('*.py') if path.is_file()}


stopping = False


def stop(*_):
    global stopping
    stopping = True


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
while not stopping:
    try:
        before = snapshot()
    except FileNotFoundError:
        continue
    child = subprocess.Popen(sys.argv[1:])
    while not stopping:
        time.sleep(0.75)
        try:
            if snapshot() != before:
                break
        except FileNotFoundError:
            continue
        if child.poll() is not None:
            sys.exit(child.returncode)
    child.terminate()
    try:
        child.wait(timeout=20)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
    if not stopping:
        print('Reloading changed Python sources', flush=True)
