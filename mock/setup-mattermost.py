"""Provision the local Mattermost workspace through Dex and the local mmctl socket."""
import json
import re
import subprocess
import sys
import time
from html import unescape
from http.cookiejar import CookieJar
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPCookieProcessor, ProxyHandler, build_opener

ORIGIN = 'http://localhost:8080'
container, postgres = sys.argv[1:]
if not container or not postgres:
    raise SystemExit('Local Mattermost is not running')


def mm(*args):
    return subprocess.check_output(
        ['docker', 'exec', container, '/mattermost/bin/mmctl', '--local', *args],
        text=True, timeout=30,
    )


def rows(*args):
    return json.loads(mm(*args, '--json') or '[]') or []


class LoopbackOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(ORIGIN + '/'):
            raise SystemExit('Unexpected external redirect during local Mattermost setup')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def provision(uid):
    browser = build_opener(ProxyHandler({}), LoopbackOnly(), HTTPCookieProcessor(CookieJar()))
    with browser.open(ORIGIN + '/local/mattermost/oauth/gitlab/login', timeout=20) as response:
        page = response.read().decode()
    form = re.search(r'<form[^>]*action="([^"]+)"', page)
    if not form:
        raise SystemExit('Mattermost did not return a local Dex sign-in form')
    action = unescape(form[1])
    if not action.startswith('/mock/dex/auth/ldap/login?'):
        raise SystemExit('Unexpected local LDAP sign-in path')
    data = urlencode({'login': uid, 'password': uid}).encode()
    with browser.open(ORIGIN + action, data, timeout=20) as response:
        if urlsplit(response.url).path.startswith('/mock/dex/'):
            raise SystemExit(f'Local Dex did not sign in {uid}')


for attempt in range(90):
    status = subprocess.check_output(
        ['docker', 'inspect', '-f', '{{.State.Health.Status}}', container], text=True
    ).strip()
    if status == 'healthy':
        break
    time.sleep(2)
else:
    raise SystemExit('Local Mattermost did not become ready')

if not any(t['name'] == 'jarvis' for t in rows('team', 'list')):
    mm('team', 'create', '--name', 'jarvis', '--display-name', 'Jarvis')

# Only read membership here. All changes go through Mattermost.
members = set(subprocess.check_output([
    'docker', 'exec', postgres, 'psql', '-U', 'mattermost', '-d', 'mattermost',
    '-AtX', '-c', """SELECT m.userid FROM teammembers m JOIN teams t ON t.id=m.teamid
                     WHERE t.name='jarvis' AND t.deleteat=0 AND m.deleteat=0"""
], text=True, timeout=20).splitlines())


def matches(email):
    return [u for u in rows('user', 'list') if u.get('email') == email]


# The first account on an empty server becomes the administrator.
for uid in ('admin', 'jarvis'):
    email = uid + '@example.test'
    found = matches(email)
    if not found:
        provision(uid)
        found = matches(email)
    if len(found) != 1 or found[0].get('auth_service') != 'gitlab' or found[0].get('delete_at'):
        raise SystemExit(f'Expected one active local Dex account for {uid}')
    user = found[0]
    if uid == 'jarvis' and 'system_admin' in user.get('roles', '').split():
        raise SystemExit('The Jarvis service account must not be a system administrator')
    if user['id'] not in members:
        mm('team', 'users', 'add', 'jarvis', user['username'])
print('Mattermost team Jarvis is ready with admin and jarvis accounts.')
