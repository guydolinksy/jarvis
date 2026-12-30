"""Request-local access to the pinned owner's stock LibreChat skills API."""
from collections import defaultdict
import re
from time import monotonic
import unicodedata

from fastapi import HTTPException
import httpx

from . import libre
from .core import cfg, digest
from .enrollment import active
from .identity import owner_address

ID = re.compile('[0-9a-f]{24}')
NAME = re.compile('[a-z0-9][a-z0-9-]{0,63}')
RESERVED = {'help', 'clear', 'compact', 'model', 'exit', 'quit', 'settings', 'anthropic', 'claude'}


def unavailable():
    return HTTPException(503, 'LibreChat skills unavailable')


def conflict():
    return HTTPException(409, 'Skill changed or name conflicts. Refresh and review.')


def canonical(info):
    if info.get('native_name') is not None:
        return info['native_name']
    name = info['name'].strip()
    plain = unicodedata.normalize('NFKD', name.casefold()).encode('ascii', 'ignore').decode()
    slug = re.sub('[^a-z0-9]+', '-', plain).strip('-')
    if not slug:
        return 'skill-' + digest(unicodedata.normalize('NFC', name.strip()))[:20]
    return slug


def fields(info):
    title = info['name'].strip()
    return dict(name=canonical(info), displayTitle=title,
                description=info['description'].strip() or title, body=info['body'])


def valid(data):
    name = data['name']
    body = data['body'].lstrip()
    if body.startswith('---') and re.search(r'(?im)^\s*(?:always-apply|alwaysApply)\s*:', body[3:].split('---', 1)[0]):
        return False
    return (bool(NAME.fullmatch(name)) and len(name) <= 64 and name not in RESERVED
            and not name.startswith(('claude-', 'anthropic-'))
            and all(len(data[k].encode('utf-16-le')) <= 2 * limit
                    for k, limit in [('displayTitle', 128), ('description', 1024), ('body', 100000)]))


def checksum(data):
    return digest(data['name'], data.get('displayTitle') or data['name'], data['description'], data['body'])


def resource(data):
    return dict(id=data['_id'], kind='skill', native_name=data['name'],
                name=data.get('displayTitle') or data['name'], description=data['description'],
                body=data.get('body', ''))


def identity(uid):
    row = active(uid)
    address = owner_address(uid) if row else None
    if not row or not address:
        raise unavailable()
    return row['owner'], address


class Library:
    """Never cache native authorization, metadata or result bodies across requests."""

    def __init__(self, uid):
        self.uid = uid
        self.owner, self.address = identity(uid)
        self.names = defaultdict(list)
        self.details = {}
        self.headers = None
        self.deadline = monotonic() + 40

    def request(self, method, suffix='', **kwargs):
        if monotonic() >= self.deadline:
            raise unavailable()
        if identity(self.uid) != (self.owner, self.address):
            raise unavailable()
        try:
            if self.headers is None:
                self.headers = libre.authorization(self.owner, self.address)
            response = httpx.request(method, cfg.librechat_internal_url + '/api/skills' + suffix,
                                     headers=self.headers, follow_redirects=False, trust_env=False,
                                     timeout=8, **kwargs)
            if suffix and method == 'GET' and response.status_code == 404:
                raise HTTPException(404, 'Resource unavailable')
            if response.status_code in (409, 412) or (response.status_code == 404 and suffix):
                raise conflict()
            if response.status_code == 400 and method != 'GET':
                raise HTTPException(422, 'LibreChat rejected the skill content')
            if response.status_code != (201 if method == 'POST' else 200):
                raise unavailable()
            result = response.json()
            if not isinstance(result, dict):
                raise unavailable()
            return result
        except (libre.Denied, RuntimeError, httpx.HTTPError, ValueError, TypeError, KeyError):
            raise unavailable() from None

    def check(self, row, *, full=False):
        if (not isinstance(row, dict) or not isinstance(row.get('_id'), str) or not ID.fullmatch(row['_id'])
                or not isinstance(row.get('author'), str) or not ID.fullmatch(row['author'])
                or not isinstance(row.get('name'), str) or not NAME.fullmatch(row['name'])
                or not isinstance(row.get('description'), str)
                or (row.get('displayTitle') is not None and not isinstance(row['displayTitle'], str))
                or type(row.get('version')) is not int or row['version'] < 1):
            raise unavailable()
        if full and (row['author'] != self.owner or not isinstance(row.get('body'), str)):
            raise unavailable()
        return row

    def load(self):
        params = {'limit': 100}
        seen, cursors = set(), set()
        for _ in range(50):
            page = self.request('GET', params=params)
            if not isinstance(page.get('skills'), list):
                raise unavailable()
            for row in page['skills']:
                # The native list includes public and shared ACL results.
                # Name uniqueness is scoped to an author within the tenant.
                if not isinstance(row, dict) or not isinstance(row.get('author'), str):
                    raise unavailable()
                if row['author'] != self.owner:
                    continue
                self.check(row)
                if row['_id'] in seen:
                    raise unavailable()
                seen.add(row['_id'])
                self.names[row['name']].append(row)
            if page.get('has_more') is False:
                return self
            cursor = page.get('after')
            if page.get('has_more') is not True or not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise unavailable()
            params['cursor'] = cursor
            cursors.add(cursor)
        raise unavailable()

    def detail(self, rid):
        if not ID.fullmatch(rid):
            raise HTTPException(404, 'Resource unavailable')
        if rid not in self.details:
            row = self.request('GET', '/' + rid)
            if row.get('author') != self.owner or row.get('_id') != rid:
                raise HTTPException(404, 'Resource unavailable')
            self.details[rid] = self.check(row, full=True)
        return self.details[rid]

    def match(self, name):
        matches = self.names.get(name, [])
        if not matches:
            return None
        if len(matches) != 1 or matches[0]['author'] != self.owner:
            raise conflict()
        summary = matches[0]
        row = self.detail(summary['_id'])
        if row['name'] != name or row['version'] != summary['version']:
            raise conflict()
        return row

    def enable_always(self, previous):
        if previous['author'] != self.owner:
            raise conflict()
        if previous.get('alwaysApply') is True:
            return
        row = self.request('PATCH', '/' + previous['_id'], json={
            'expectedVersion': previous['version'], 'alwaysApply': True})
        self.check(row, full=True)
        if (row['_id'] != previous['_id'] or row.get('alwaysApply') is not True
                or checksum(row) != checksum(previous)):
            raise conflict()

    def write(self, data, previous=None, *, always=False):
        if not valid(data):
            raise HTTPException(422, 'Skill exceeds native limits or has an invalid name')
        if previous is None:
            row = self.request('POST', json=dict(data, alwaysApply=True) if always else data)
        else:
            if previous['author'] != self.owner or previous['name'] != data['name']:
                raise conflict()
            # Stock v0.8.9 otherwise resets alwaysApply on a body-only
            # edit that contains no inline always-apply declaration.
            row = self.request('PATCH', '/' + previous['_id'], json={
                'alwaysApply': always or previous.get('alwaysApply') is True,
                'expectedVersion': previous['version'], 'description': data['description'],
                'displayTitle': data['displayTitle'], 'body': data['body']})
            if row.get('_id') != previous['_id']:
                raise conflict()
        self.check(row, full=True)
        if checksum(row) != checksum(data) or (always and row.get('alwaysApply') is not True):
            raise conflict()
        return resource(row)
