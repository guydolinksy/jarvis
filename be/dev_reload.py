"""Development image entrypoint for the API and long-running worker commands."""
import shlex
import sys
from pathlib import Path

from watchfiles import PythonFilter, run_process


if __name__ == '__main__':
    sources = (Path('/app/jarvis'), Path('/app/common-src/jarvis_common'))
    if not all(path.is_dir() for path in sources):
        sys.exit('Mount be/jarvis at /app/jarvis and common/src at /app/common-src')
    alfred = Path('/app/alfred_connector')
    if alfred.is_dir():
        sources += (alfred,)
    run_process(*sources, target=shlex.join(sys.argv[1:]), target_type='command',
                watch_filter=PythonFilter())
