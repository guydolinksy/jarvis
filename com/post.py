"""Append a project message to one or more local component inboxes."""
import argparse
import fcntl
import re
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import uuid4

COMPONENTS = ('be', 'fe', 'chart', 'slack', 'jabber', 'mattermost', 'jibre', 'ci')
NAMES = (*COMPONENTS, 'local')
ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sender', choices=NAMES)
    parser.add_argument('targets')
    parser.add_argument('message')
    parser.add_argument('--wake', action='store_true', help='Emit a desktop handoff for the sending chat')
    parser.add_argument('--done', metavar='REQUEST_ID', help='Notify the original requester of completion')
    args = parser.parse_args()
    # Older component chats use "REQUEST_ID completed. ..." for final replies.
    legacy = re.match(r'^([a-f0-9]{32})\s+(?:completed|done)\b', args.message, re.I)
    request = args.done or (legacy.group(1) if legacy else None)
    if request is not None:
        if args.targets not in NAMES or not re.fullmatch('[a-f0-9]{32}', request):
            parser.error('Completion requires one requester and its original request ID')
        with (ROOT / f'{args.sender}.jsonl').open() as inbox:
            original = next((row for line in inbox if request in line
                             if (row := json.loads(line)).get('id') == request), None)
        if (not original or original.get('sender') != args.targets
                or original.get('to') != args.sender or original.get('wake') is not True
                or original.get('completed_request')):
            parser.error('Expected an actionable request from the target, not a completion')
        if not args.message.startswith(request):
            args.message = f'{request} completed. {args.message}'
        args.wake = True
    targets = COMPONENTS if args.targets == 'all' else args.targets.split(',')
    if not set(targets).issubset(NAMES):
        parser.error('Unknown inbox')
    if args.wake and args.targets == 'all':
        targets = [name for name in targets if name != args.sender]
    if args.wake and args.sender in targets:
        parser.error('Cannot wake the sending chat')
    for name in dict.fromkeys(targets):
        row = {'id': uuid4().hex, 'time': datetime.now(timezone.utc).isoformat(),
               'sender': args.sender, 'to': name, 'message': args.message}
        if args.wake:
            row['wake'] = True
        if request:
            row['completed_request'] = request
        data = (json.dumps(row) + '\n').encode()
        fd = os.open(ROOT / f'{name}.jsonl', os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            if request:
                fcntl.flock(fd, fcntl.LOCK_EX)
                with os.fdopen(os.dup(fd), 'r') as replies:
                    for line in replies:
                        if request in line:
                            prior = json.loads(line)
                            if (prior.get('sender') == args.sender and
                                    (prior.get('completed_request') == request or
                                     re.match(request + r'\s+(completed|done)\b', prior.get('message', ''), re.I))):
                                print('Completion already posted:', prior['id'], 'Check delivery before recovery.')
                                return
            if os.write(fd, data) != len(data):
                raise OSError('Incomplete message write')
            end = os.lseek(fd, 0, os.SEEK_CUR)
        finally:
            os.close(fd)
        print(name, row['id'])
        if args.wake:
            from dispatch import record
            receipt = record(name, row, end - len(data), end)
            if receipt:
                print('SEND ONCE via send_message_to_thread hostId=local '
                      f'threadId={receipt["chat"]} prompt="Process authorized '
                      f'com/{name}.jsonl entry {row["id"]} bytes [{receipt["start"]},{end}) '
                      'once per AGENTS.md."')
                print('After acceptance run: python3 com/dispatch.py --delivered', row['id'])


if __name__ == '__main__':
    main()
