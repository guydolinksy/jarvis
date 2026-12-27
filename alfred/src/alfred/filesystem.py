"""Local metadata snapshot. No content reads or network operations."""
import os
from pathlib import Path


def snapshot(root: Path, cancelled):
    def failed(error):
        raise error

    def metadata(path):
        stat = path.stat(follow_symlinks=False)
        return stat.st_mtime_ns, stat.st_size

    items = {root: metadata(root)}
    if root.is_dir() and not root.is_symlink():
        for directory, dirs, files in os.walk(root, onerror=failed):
            if cancelled():
                return None
            for name in dirs + files:
                path = Path(directory) / name
                items[path] = metadata(path)
    return items
