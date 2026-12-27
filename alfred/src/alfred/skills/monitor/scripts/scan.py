"""Compare one scan against the last complete snapshot of each path."""
from datetime import datetime, timezone
from pathlib import Path

from ....filesystem import snapshot


def scan(paths, previous, report, cancelled):
    previous = {key: value for key, value in previous.items() if key in paths}
    for key in paths:
        if cancelled():
            break
        try:
            current = snapshot(Path(key), cancelled)
            if current is None:
                break
            changed = report.get(key, {}).get('last_change')
            if key in previous and previous[key] != current:
                changed = datetime.now(timezone.utc).isoformat()
            previous[key] = current
            report[key] = dict(entries=len(current), last_change=changed)
        except OSError:
            report[key] = dict(error='Unavailable')
    return previous
