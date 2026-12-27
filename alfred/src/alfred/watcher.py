"""Own the monitor thread and its cancellation boundary."""
from threading import Condition, Thread

from .skills.monitor.scripts.scan import scan


class Watcher:
    def __init__(self, paths):
        self.condition = Condition()
        self.paths = tuple(paths)
        self.status = {}
        self.thread = Thread(target=self.run, name='Alfred file watcher', daemon=True)

    def update(self, paths):
        with self.condition:
            self.paths = tuple(paths)
            self.status = {}
            self.condition.notify_all()

    def stop(self):
        with self.condition:
            self.paths = None
            self.condition.notify_all()
        self.thread.join(timeout=5)

    def run(self):
        previous = {}
        while True:
            with self.condition:
                paths = self.paths
                if paths is None:
                    return
                report = self.status.copy()
            previous = scan(paths, previous, report, lambda: self.paths is not paths)
            with self.condition:
                if self.paths is paths:
                    self.status = report
                    self.condition.wait(timeout=5)
