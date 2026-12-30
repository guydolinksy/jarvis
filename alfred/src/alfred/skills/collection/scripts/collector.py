"""Collector-local transactions and pairing-scoped pull access."""
import hashlib
import json
import re
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from pathlib import PurePosixPath, PureWindowsPath
from uuid import uuid4


def transcript_id(body):
    metadata = body.get('metadata') if isinstance(body, dict) else None
    value = metadata.get('transcript_id') if isinstance(metadata, dict) else None
    if isinstance(value, str) and re.fullmatch(r'alfred-[0-9a-f]{32}', value):
        return value
    return None


MAX_REVISION = 2**63 - 1


def absolute_path(path):
    return (isinstance(path, str) and bool(path.strip()) and '\x00' not in path
            and (PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute()))


def valid_file(body):
    metadata = body.get('metadata') if isinstance(body, dict) else None
    if not isinstance(metadata, dict) or 'transcript_id' in metadata:
        return False
    revision = metadata.get('file_revision')
    return (absolute_path(metadata.get('original_path'))
            and type(revision) is int and 0 < revision <= MAX_REVISION)


def retryable_body(transcript, body):
    try:
        item = json.loads(body)
        return transcript_id(item) is not None if transcript else valid_file(item)
    except (TypeError, ValueError):
        return False


RETRYABLE = """device=? AND state IN ('failed','uncertain')
               AND retryable_body(transcript,body)"""


def stage_file(db, device, source, metadata, data):
    if 'file_revision' in metadata:
        raise ValueError('metadata.file_revision is reserved for Alfred')
    path = metadata.get('original_path', source)
    if not absolute_path(path):
        raise ValueError('metadata.original_path requires an absolute POSIX or Windows path')
    metadata = dict(metadata, original_path=path)
    payload = json.dumps([metadata, data], sort_keys=True, allow_nan=False)
    digest = hashlib.sha256(payload.encode()).digest()
    previous = db.execute("""SELECT digest FROM file_sources
                             WHERE device=? AND source=? AND path=?""",
                          (device, source, path)).fetchone()
    if previous and previous[0] == digest:
        return

    # BEGIN IMMEDIATE serializes this allocation with the queue insert and checkpoint.
    highest = db.execute('SELECT max(revision) FROM file_sources').fetchone()[0] or 0
    revision = max(time.time_ns(), highest + 1)
    if revision > MAX_REVISION:
        raise OverflowError('Alfred file revision exhausted')
    db.execute("""INSERT INTO file_sources VALUES(?,?,?,?,?)
                  ON CONFLICT(device,source,path) DO UPDATE SET
                  digest=excluded.digest, revision=excluded.revision""",
               (device, source, path, digest, revision))
    metadata['file_revision'] = revision
    body = json.dumps(dict(metadata=metadata, data=data), allow_nan=False)
    # A binary queue key cannot collide with a collector's text transcript key.
    # Each revision owns a separate row even while an earlier send is in flight.
    db.execute("INSERT INTO items VALUES(?,?,0,?, 'pending', ?, NULL)",
               (device, revision.to_bytes(8, 'big'), body, time.time()))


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
                CREATE TABLE IF NOT EXISTS file_sources(
                    device TEXT, source TEXT, path TEXT, digest BLOB, revision INTEGER UNIQUE,
                    PRIMARY KEY(device,source,path));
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
            db.create_function('retryable_body', 2, retryable_body)
            yield db

    def checkpoint(self, device):
        with self.db() as db:
            row = db.execute('SELECT value FROM checkpoints WHERE device=?', (device,)).fetchone()
            return json.loads(row[0]) if row else None

    def stage(self, device, checkpoint, items):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            for source, metadata, data, transcript in items:
                if not isinstance(metadata, dict) or not isinstance(source, str) or not source:
                    raise ValueError('Invalid item')
                if 'transcript_id' in metadata:
                    raise ValueError('metadata.transcript_id is reserved for Alfred')
                if not transcript:
                    stage_file(db, device, source, metadata, data)
                    continue
                if db.execute('SELECT 1 FROM items WHERE device=? AND source=?',
                              (device, source)).fetchone():
                    continue
                metadata = dict(metadata, transcript_id='alfred-' + uuid4().hex)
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
                    body=CASE WHEN ? IS NULL THEN body ELSE NULL END
                    WHERE device=? AND source=? AND state='sending'""",
                           (state, time.time(), remote, remote, device, source))

    def can_retry(self, device):
        with self.db() as db:
            return db.execute(f'SELECT 1 FROM items WHERE {RETRYABLE} LIMIT 1',
                              (device,)).fetchone() is not None

    def retry(self, device):
        with self.db() as db:
            db.execute(f"UPDATE items SET state='pending',changed=? WHERE {RETRYABLE}",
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
