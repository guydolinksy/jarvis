"""Collector-local transactions and pairing-scoped pull access."""
import json
import sqlite3
import sys
import time
from contextlib import closing, contextmanager


class Queue:
    """One file per component. Scope checkpoints and stable source IDs to a pairing."""
    def __init__(self, root, key):
        folder = root / 'components' / key
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Acquire this before crash recovery. A second launch can reach the
        # component before the operating system rejects its control port.
        self.guard = (folder / 'owner.lock').open('a+b')
        self.guard.seek(0)
        if sys.platform == 'win32':
            import msvcrt
            msvcrt.locking(self.guard.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.path = folder / 'queue.sqlite'
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS checkpoints(device TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS items(
                    device TEXT, source TEXT, transcript INTEGER, body TEXT,
                    state TEXT, changed REAL, remote TEXT, PRIMARY KEY(device,source));
                CREATE INDEX IF NOT EXISTS pending ON items(device,state,transcript);
                CREATE INDEX IF NOT EXISTS activity ON items(changed);
                UPDATE items SET state='uncertain',changed=strftime('%s','now') WHERE state='sending';
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            yield db

    def checkpoint(self, device):
        with self.db() as db:
            row = db.execute('SELECT value FROM checkpoints WHERE device=?', (device,)).fetchone()
            return json.loads(row[0]) if row else None

    def stage(self, device, checkpoint, items):
        with self.db() as db:
            for source, metadata, data, transcript in items:
                if not isinstance(metadata, dict) or not isinstance(source, str) or not source:
                    raise ValueError('Invalid item')
                body = json.dumps(dict(metadata=metadata, data=data), allow_nan=False)
                db.execute("""INSERT INTO items VALUES(?,?,?,?, 'pending', ?, NULL)
                              ON CONFLICT(device,source) DO NOTHING""",
                           (device, source, int(bool(transcript)), body, time.time()))
            db.execute('INSERT OR REPLACE INTO checkpoints VALUES(?,?)',
                       (device, json.dumps(checkpoint, allow_nan=False)))

    def has_pending(self, device, transcript):
        with self.db() as db:
            return db.execute("SELECT 1 FROM items WHERE device=? AND state='pending' AND transcript=? LIMIT 1",
                              (device, transcript)).fetchone() is not None

    def take(self, device, transcript):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute("""SELECT source,body FROM items
                WHERE device=? AND state='pending' AND transcript=? ORDER BY rowid LIMIT ?""",
                              (device, transcript, 1 if transcript else 32)).fetchall()
            db.executemany("UPDATE items SET state='sending' WHERE device=? AND source=?",
                           [(device, source) for source, _ in rows])
            return [(source, json.loads(body)) for source, body in rows]

    def finish(self, device, rows, ids, failed):
        with self.db() as db:
            for index, (source, _) in enumerate(rows):
                remote = ids[index]
                state = 'uploaded' if remote else 'failed' if index in failed else 'uncertain'
                db.execute("""UPDATE items SET state=?, changed=?, remote=?,
                    body=CASE WHEN ? IS NULL THEN body ELSE NULL END WHERE device=? AND source=?""",
                           (state, time.time(), remote, remote, device, source))

    def retry(self, device):
        with self.db() as db:
            db.execute("UPDATE items SET state='pending',changed=? WHERE device=? AND state='failed'",
                       (time.time(), device))

    def counts(self, since=0):
        with self.db() as db:
            return dict(db.execute("""SELECT state,count(*) FROM items
                WHERE changed>=? GROUP BY state""", (since,)))


class Pull:
    def __init__(self, queue, device):
        self._queue = queue
        self._device = device

    def checkpoint(self):
        return self._queue.checkpoint(self._device)

    def stage(self, checkpoint, items):
        self._queue.stage(self._device, checkpoint, items)
