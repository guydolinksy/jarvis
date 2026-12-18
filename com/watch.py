"""Replay unhandled lines and follow a local inbox without truncating it."""
import argparse
import time

from post import NAMES, ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('component', choices=NAMES)
    parser.add_argument('--after', type=int, default=0)
    args = parser.parse_args()
    path = ROOT / f'{args.component}.jsonl'
    path.touch(mode=0o600)
    with path.open(encoding='utf-8') as inbox:
        number = 0
        while True:
            offset = inbox.tell()
            line = inbox.readline()
            if not line.endswith('\n'):
                inbox.seek(offset)
                time.sleep(1)
                continue
            number += 1
            if number > args.after:
                print(line, end='', flush=True)


if __name__ == '__main__':
    main()
