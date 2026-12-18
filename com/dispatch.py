"""Local Jarvis inbox dispatcher. File accounting only. Never invokes a model or a Codex CLI."""
import argparse
import fcntl
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time

from post import ROOT, NAMES

STATE = ROOT / 'dispatch.json'
LOG = ROOT / 'dispatch.log'
CHATS = {
    'be': '01a28625-4ec4-7c23-8d6a-80c03ad76dfa',
    'fe': '01a28625-5808-7251-ac05-4c2414b0a035',
    'chart': '01a28625-4bbd-7dd3-95fb-13b870ef7474',
    'slack': '01a28625-51e1-7540-b690-cad7194785a3',
    'jabber': '01a28625-54fa-7621-a35b-446d3073cd97',
    'mattermost': '01a28625-5b6e-70e0-a5eb-23a0be8a6e30',
    'jibre': '01a28625-5eb0-7b00-a78f-c1dbe93f2477',
    'ci': '01a28625-6237-7091-9962-b50171972e3b',
    'local': '01a28625-4898-7330-8e8f-92d80897927d',
}


def save(offsets):
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(offsets))
    tmp.replace(STATE)


STOP = ROOT / 'dispatch.stop'
PENDING = ROOT / 'dispatch-pending'


DELIVERED = ROOT / 'dispatch-delivered'


def record(name, entry, start, end):
    """Idempotent across the posting process, file watcher and restarts."""
    key = entry.get('id')
    if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}', key):
        raise ValueError('Invalid wake ID')
    PENDING.mkdir(mode=0o700, exist_ok=True)
    queued = PENDING / (key + '.json')
    sent = DELIVERED / queued.name
    if sent.exists():
        return
    payload = dict(id=key, sender=entry['sender'], target=name, chat=CHATS[name],
                   start=start, end=end, status='awaiting-desktop-handoff')
    tmp = PENDING / f'.{key}.{os.getpid()}.tmp'
    try:
        with tmp.open('x') as handle:
            os.chmod(tmp, 0o600)
            json.dump(payload, handle)
        try:
            os.link(tmp, queued)
        except FileExistsError:
            pass
        if sent.exists():
            queued.unlink(missing_ok=True)
    finally:
        tmp.unlink(missing_ok=True)
    return payload


def delivered(key):
    if not re.fullmatch('[a-f0-9]{32}', key):
        raise SystemExit('Expected an exact wake ID')
    DELIVERED.mkdir(mode=0o700, exist_ok=True)
    source = PENDING / (key + '.json')
    target = DELIVERED / source.name
    if not target.exists():
        if not source.exists():
            raise SystemExit('Unknown wake ID')
        source.replace(target)
    print('Desktop handoff accepted:', key)


def run():
    os.umask(0o077)
    lock = (ROOT / 'dispatch.lock').open('a+')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    logging.basicConfig(filename=LOG, level=logging.INFO, format='%(asctime)s %(message)s')
    if set(CHATS) != set(NAMES):
        raise RuntimeError('Missing local chat mapping')
    paths = {name: ROOT / f'{name}.jsonl' for name in NAMES}
    for path in paths.values():
        path.touch(exist_ok=True)
    offsets = json.loads(STATE.read_text()) if STATE.exists() else {
        name: path.stat().st_size for name, path in paths.items()}
    save(offsets)
    PENDING.mkdir(mode=0o700, exist_ok=True)
    STOP.unlink(missing_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: STOP.touch())
    logging.info('Started file-only monitor pid=%d', os.getpid())
    while not STOP.exists():
        for name, path in paths.items():
            if STOP.exists():
                return
            start = offsets[name]
            if path.stat().st_size <= start:
                continue
            with path.open('rb') as inbox:
                inbox.seek(start)
                batch = inbox.read()
            complete = batch[:batch.rfind(b'\n') + 1]
            if not complete:
                continue
            position = start
            for line in complete.splitlines(keepends=True):
                end = position + len(line)
                try:
                    row = json.loads(line)
                    if (isinstance(row, dict) and row.get('wake') is True
                            and row.get('to') == name and row.get('sender') in NAMES
                            and row['sender'] != name):
                        record(name, row, position, end)
                except ValueError:
                    logging.warning('Invalid entry in %s at byte %d', name, position)
                position = end
            if position != start:
                offsets[name] = position
                save(offsets)
        time.sleep(2)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    actions = parser.add_mutually_exclusive_group()
    for action in ('start', 'status', 'stop'):
        actions.add_argument('--' + action, action='store_true')
    actions.add_argument('--delivered', metavar='WAKE_ID')
    args = parser.parse_args()
    os.umask(0o077)
    if args.delivered:
        delivered(args.delivered)
    elif args.status or args.stop:
        with (ROOT / 'dispatch.lock').open('a+') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                print('stopped')
            except BlockingIOError:
                if args.stop:
                    STOP.touch()
                print('stopping' if STOP.exists() else 'running')
        for receipt in sorted(PENDING.glob('*.json')):
            label = 'Needs desktop handoff:' if len(receipt.stem) == 32 and '-' not in receipt.stem else 'Historical receipt (do not replay):'
            print(label, receipt.name)
    elif args.start:
        with LOG.open('a') as log:
            subprocess.Popen([sys.executable, str(ROOT / "dispatch.py")],
                             cwd=ROOT.parent, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    else:
        run()
