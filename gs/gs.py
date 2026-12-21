"""Read a complete directory snapshot before publishing it to MongoDB."""
import base64
import json
import os
import re
import ssl
from urllib.parse import quote, urlsplit

import httpx

env = os.environ


def dex_subject(uid, connector):
    # Dex IDTokenSubject protobuf: string user_id = 1, string conn_id = 2.
    def field(tag, value):
        data = value.encode()
        n = len(data)
        prefix = bytearray([tag])
        while n >= 128:
            prefix.append(128 | (n & 127))
            n >>= 7
        prefix.append(n)
        return bytes(prefix) + data

    return base64.urlsafe_b64encode(field(10, uid) + field(18, connector)).rstrip(b'=').decode()


def scalar(value):
    if isinstance(value, (tuple, list)):
        if len(value) > 1:
            raise ValueError('Ambiguous directory attribute')
        value = value[0] if value else None
    if value is not None and not isinstance(value, str):
        raise ValueError('Expected a string attribute')
    return value


def directory_email(value):
    """Keep membership even when no unambiguous address is available."""
    try:
        address = scalar(value)
    except ValueError:
        return None
    if address and len(address) <= 254 and re.fullmatch(r'[^@\s<>;,]+@[^@\s<>;,]+', address):
        return address
    return None


def keycloak(groups, aliases, ca):
    base = env['KC_URL'].rstrip('/')
    if urlsplit(base).scheme != 'https':
        raise ValueError('Keycloak requires HTTPS')
    realm = quote(env['KC_REALM'], safe='')
    root = base + '/admin/realms/' + realm
    with httpx.Client(timeout=30, trust_env=False, verify=ssl.create_default_context(cafile=ca)) as api:
        response = api.post(base + '/realms/' + realm + '/protocol/openid-connect/token',
                            data={'grant_type': 'client_credentials', 'client_id': env['KC_CLIENT_ID'],
                                  'client_secret': env['KC_CLIENT_SECRET']})
        api.headers['Authorization'] = 'Bearer ' + response.raise_for_status().json()['access_token']
        for group in groups:
            key = aliases.get(group, group)
            if key.startswith('/'):
                path = '/'.join(quote(part, safe='') for part in key.split('/'))
                key = api.get(root + '/group-by-path' + path).raise_for_status().json()['id']
            url = root + '/groups/' + quote(key, safe='') + '/members'
            seen = set()
            while True:
                rows = api.get(url, params={'first': len(seen), 'max': 100,
                                           'briefRepresentation': 'false'}).raise_for_status().json()
                if not isinstance(rows, list):
                    raise ValueError('Invalid Keycloak page')
                if not rows:
                    break
                for row in rows:
                    if row['id'] in seen:
                        raise ValueError('Repeated Keycloak member')
                    seen.add(row['id'])
                    if row['enabled'] is not True:
                        continue
                    name = ' '.join(filter(None, [row.get('firstName'), row.get('lastName')]))
                    mail = row.get('email') if row.get('emailVerified') is True else None
                    yield group, row['id'], name or row['username'], directory_email(mail)


def ldap(groups, aliases, ca):
    from ldap3 import Connection, Server, Tls, NONE
    from ldap3.utils.conv import escape_filter_chars

    url = urlsplit(env['LDAP_URL'])
    if url.scheme != 'ldaps' or not url.hostname:
        raise ValueError('LDAP requires LDAPS')
    server = Server(url.hostname, port=url.port or 636, use_ssl=True, get_info=NONE,
                    tls=Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=ca), connect_timeout=15)
    uid, label = env['LDAP_SUBJECT_ATTR'], env['LDAP_NAME_ATTR']
    mail = env.get('LDAP_EMAIL_ATTR', 'mail')
    attributes = sorted({uid, label, mail} - {'DN', ''})
    connector = env.get('DEX_CONNECTOR_ID')
    template = env['LDAP_USER_FILTER']
    if '{group}' not in template:
        raise ValueError('Missing LDAP group placeholder')
    with Connection(server, user=env['LDAP_BIND_DN'], password=env['LDAP_BIND_PASSWORD'],
                    auto_bind=True, auto_referrals=False, raise_exceptions=True, receive_timeout=30) as conn:
        for group in groups:
            query = template.replace('{group}', escape_filter_chars(aliases.get(group, group)))
            seen = set()
            cookie = None
            while True:
                conn.search(env['LDAP_BASE_DN'], query, attributes=attributes,
                            paged_size=500, paged_cookie=cookie, paged_criticality=True)
                if conn.result['result'] != 0:
                    raise ValueError('Incomplete LDAP search')
                for entry in conn.response:
                    if entry['type'] != 'searchResEntry':
                        raise ValueError('Incomplete LDAP subtree')
                    values = dict(entry['attributes'], DN=entry['dn'])
                    subject = scalar(values[uid])
                    if not subject or subject in seen:
                        raise ValueError('Missing or ambiguous LDAP subject')
                    seen.add(subject)
                    if connector:
                        subject = dex_subject(subject, connector)
                    address = directory_email(values.get(mail)) if mail else None
                    yield group, subject, scalar(values.get(label)) or subject, address
                cookie = conn.result['controls']['1.2.840.113556.1.4.319']['value']['cookie']
                if not cookie:
                    break


def run():
    aliases = json.loads(env.get('GS_GROUP_MAP', '{}'))
    source = {'ldap': ldap, 'keycloak': keycloak}[env['GS_PROVIDER']]
    from .group_sync import Member, Settings, synchronize

    def scan(groups):
        members = {}
        records = source(groups, aliases, env.get('GS_CA_FILE')) if groups else ()
        for group, subject, name, email in records:
            member = Member(subject=subject, name=name, email=email, groups={group})
            person = members.setdefault(subject, member)
            if person.name != name:
                raise ValueError('Conflicting directory identities')
            if person.email != email:
                person.email = None
            person.groups.add(group)
        return members.values()

    print('Members:', synchronize(Settings(), scan))


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        # Never log directory responses, settings, identities or MongoDB commands.
        raise SystemExit(f'Group sync failed: {type(exc).__name__}') from None
