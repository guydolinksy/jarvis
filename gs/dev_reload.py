"""Restart the local sync loop on edits to mounted Python sources."""
import shlex
import sys
from pathlib import Path

from watchfiles import PythonFilter, run_process


if __name__ == '__main__':
    sources = (Path('/app/gs'), Path('/app/common/src/jarvis_common'))
    if not all(path.is_dir() for path in sources):
        sys.exit('Mount gs at /app/gs and common/src at /app/common/src')
    run_process(*sources, target=shlex.join(sys.argv[1:]), target_type='command',
                watch_filter=PythonFilter())
