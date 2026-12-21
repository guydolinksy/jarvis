"""Discover LDAP groups and read configured memberships for MongoDB."""
from collections import Counter
import os
import re
import ssl
from urllib.parse import urlsplit

from jarvis_common.codec import normalize_email

env = os.environ


def scalar(value):
    if isinstance(value, (tuple, list)):
        if len(value) > 1:
            raise ValueError('Ambiguous directory attribute')
        value = value[0] if value else None
    if value is not None and not isinstance(value, str):
        raise ValueError('Expected a string attribute')
    return value


def directory_emails(value):
    """Count every address on ambiguous entries so none can match another user."""
    values = value if isinstance(value, (list, tuple)) else [value]
    return tuple(normalize_email(item) for item in values)


def valid_email(address):
    return (len(address) <= 254 and
            re.fullmatch(r'[^@\s<>;,\x00-\x1f\x7f]+@[^@\s<>;,\x00-\x1f\x7f]+', address) is not None)


def ldap_entries(conn, base, query, attributes):
    cookie = None
    while True:
        conn.search(base, query, attributes=attributes,
                    paged_size=500, paged_cookie=cookie, paged_criticality=True)
        if conn.result['result'] != 0:
            raise ValueError('Incomplete LDAP search')
        for entry in conn.response:
            if entry['type'] != 'searchResEntry':
                raise ValueError('Incomplete LDAP subtree')
            yield entry['dn'], entry['attributes']
        cookie = conn.result['controls']['1.2.840.113556.1.4.319']['value']['cookie']
        if not isinstance(cookie, bytes):
            raise ValueError('Invalid LDAP paging cookie')
        if not cookie:
            return


def discover_groups(conn, base):
    query = env.get('LDAP_GROUP_FILTER') or (
        '(|(objectClass=group)(objectClass=groupOfNames)'
        '(objectClass=groupOfUniqueNames)(objectClass=posixGroup))')
    identifier = env.get('LDAP_GROUP_ID_ATTR', 'dn')
    label = env.get('LDAP_GROUP_NAME_ATTR', 'cn')
    attributes = {label}
    use_dn = identifier.casefold() == 'dn'
    if not use_dn:
        attributes.add(identifier)
    if any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9-]*|[0-9]+(?:[.][0-9]+)+', attr)
           for attr in attributes):
        raise ValueError('Expected explicit LDAP group attributes')
    catalog = {}
    for dn, values in ldap_entries(conn, env.get('LDAP_GROUP_BASE_DN') or base,
                                   query, sorted(attributes)):
        group_id = dn if use_dn else scalar(values.get(identifier))
        if not group_id or not group_id.strip() or group_id in catalog:
            raise ValueError('Missing or duplicate LDAP group ID')
        name = scalar(values.get(label))
        catalog[group_id] = name if name and name.strip() else group_id
    return catalog


def ldap(groups, ca):
    from .group_sync import Member
    from ldap3 import Connection, Server, Tls, NONE
    from ldap3.utils.conv import escape_filter_chars

    url = urlsplit(env['LDAP_URL'])
    if url.scheme != 'ldaps' or not url.hostname:
        raise ValueError('LDAP requires LDAPS')
    server = Server(url.hostname, port=url.port or 636, use_ssl=True, get_info=NONE,
                    tls=Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=ca), connect_timeout=15)
    label = env['LDAP_NAME_ATTR']
    mail = env.get('LDAP_EMAIL_ATTR', 'mail')
    if not mail.strip() or mail == 'DN' or label == 'DN':
        raise ValueError('Expected LDAP email and display name attributes')
    attributes = sorted({label, mail})
    template = env['LDAP_USER_FILTER']
    if '{group}' not in template:
        raise ValueError('Missing LDAP group placeholder')
    bind_dn, password = env['LDAP_BIND_DN'], env['LDAP_BIND_PASSWORD']
    if not bind_dn.strip() or not password:
        raise ValueError('LDAP bind credentials are required')
    with Connection(server, user=bind_dn, password=password,
                    auto_bind=True, auto_referrals=False, raise_exceptions=True, receive_timeout=30) as conn:
        base = env['LDAP_BASE_DN']
        catalog = discover_groups(conn, base)
        # A DN is only used to recognize the same entry across group results.
        entries = {}
        counts = Counter()
        for group in groups:
            if not group.strip():
                raise ValueError('Missing LDAP group identifier')
            query = template.replace('{group}', escape_filter_chars(group))
            for dn, values in ldap_entries(conn, base, query, attributes):
                if not dn:
                    raise ValueError('Missing directory entry DN')
                addresses = directory_emails(values.get(mail))
                if dn in entries:
                    previous, _, memberships = entries[dn]
                    if previous != addresses or group in memberships:
                        raise ValueError('Inconsistent LDAP group membership')
                    memberships.add(group)
                else:
                    counts.update(addresses)
                    entries[dn] = (addresses, values.get(label), {group})

        members = []
        for addresses, name, memberships in entries.values():
            if len(addresses) != 1:
                continue
            address = addresses[0]
            if counts[address] == 1 and valid_email(address):
                members.append(Member(name=scalar(name) or address, email=address, groups=memberships))
        return catalog, members


def run():
    from .group_sync import Settings, synchronize

    def scan(groups):
        return ldap(groups, env.get('GS_CA_FILE'))

    print('Members:', synchronize(Settings(), scan))


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        # Never log directory responses, settings, identities or MongoDB commands.
        raise SystemExit(f'Group sync failed: {type(exc).__name__}') from None
