"""Local Compose runner. Production CronJobs use the one-shot gs.gs command."""
import os
import signal
from threading import Event

from .gs import run


def main():
    interval = int(os.environ.get('GS_INTERVAL', '30'))
    if interval < 1:
        raise SystemExit('GS_INTERVAL must be a positive number of seconds')
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    while not stop.is_set():
        try:
            run()
        except Exception as exc:
            print(f'Group sync failed: {type(exc).__name__}. Retrying in {interval}s.')
        stop.wait(interval)


if __name__ == '__main__':
    main()
