"""Create the local Mattermost team and Jarvis service account."""
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
from html import unescape
import re


def run(*args, data=None):
    return subprocess.run(args, input=data, text=True, stdout=subprocess.PIPE, check=True).stdout


def mm(*args):
    return run('docker', 'exec', 'jarvis-mock-mattermost-1', '/mattermost/bin/mmctl', '--local', *args)


def web(cookie, path, *args, data=None):
    return run('curl', '-fsS', '--max-time', '20', '--noproxy', '*', '--resolve',
               'dex.localhost:8080:127.0.0.1', '-b', cookie, '-c', cookie, *args,
               'http://localhost:8080' + path, data=data)


def login(cookie, path, user):
    page = web(cookie, path, '-L')
    action = unescape(re.search(r'<form method="post" action="([^"]+)"', page)[1])
    if not action.startswith('/mock/dex/auth/ldap/login?'):
        raise ValueError('Unexpected Dex login action')
    run('curl', '-fsSL', '--max-time', '20', '--noproxy', '*', '--resolve',
        'dex.localhost:8080:127.0.0.1', '-b', cookie, '-c', cookie,
        '--data-binary', '@-', 'http://dex.localhost:8080' + action,
        data=f'login={user}&password={user}')


def put(cookie, path, value):
    web(cookie, '/api/v1/' + path, '-X', 'PUT', '-H', 'Origin: http://localhost:8080',
        '-H', 'Content-Type: application/json', '--data-binary', '@-', data=json.dumps(value))


def setup(directory):
    for path in ('/mock/mattermost/api/v4/system/ping', '/mock/dex/.well-known/openid-configuration',
                 '/api/v1/auth/login'):
        for attempt in range(60):
            if subprocess.run(['curl', '-fs', '--noproxy', '*', '--max-time', '3',
                               '-o', '/dev/null', 'http://localhost:8080' + path]).returncode == 0:
                break
            time.sleep(1)
        else:
            raise SystemExit(f'Mock startup timed out at {path}')
    cookie = str(Path(directory) / 'session')
    login(cookie, '/api/v1/auth/login', 'admin')
    if json.loads(web(cookie, '/api/v1/me')).get('admin') is not True:
        raise ValueError('The fixture requires the local LDAP administrator')
    # Team membership creates platform accounts. The connector resolves recipients.
    names = []
    accounts = json.loads(mm('user', 'list', '--json') or '[]') or []
    for uid in ('admin', 'engineer', 'manager'):
        if not any(u.get('email') == uid + '@example.test' for u in accounts):
            login(str(Path(directory) / uid), '/mock/mattermost/oauth/gitlab/login', uid)
    accounts = json.loads(mm('user', 'list', '--json') or "[]") or []
    for uid in ('admin', 'engineer', 'manager'):
        account = next(u for u in accounts if u.get('email') == uid + '@example.test'
                       and u.get('auth_service') == 'gitlab')
        names.append(account['username'])
    if not any(u['username'] == 'jarvis-bot' for u in accounts):
        mm('user', 'create', '--username', 'jarvis-bot', '--email', 'jarvis-bot@example.test',
           '--email-verified', '--password', 'X7!' + secrets.token_hex(24))
    if not any(team['name'] == 'jarvis' for team in json.loads(mm('team', 'list', '--json') or '[]') or []):
        mm('team', 'create', '--name', 'jarvis', '--display-name', 'Jarvis')
    mm('team', 'users', 'add', 'jarvis', 'jarvis-bot', *names)
    if not json.loads(web(cookie, '/api/v1/settings/mattermost'))['configured']:
        token, = json.loads(mm('token', 'generate', 'jarvis-bot', 'jarvis-local', '--json'))
        put(cookie, 'settings/mattermost', dict(user_id=token['user_id'], token=token['token'],
            base_url='http://mock-mattermost:8065/mock/mattermost', enabled=True, receive_enabled=True))
    existing = {g['group_id'] for g in json.loads(web(cookie, '/api/v1/groups'))}
    for priority, group in enumerate(('engineering', 'management'), 1):
        if '/' + group not in existing:
            put(cookie, 'groups/%2F' + group, dict(enabled=True, priority=priority * 10,
                platforms=[], system_prompt=f'Help the {group} team with onboarding.'))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        setup(folder)
