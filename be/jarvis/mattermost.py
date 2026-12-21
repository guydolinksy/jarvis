"""Admin-selected Mattermost site and bounded, address-pinned token verification."""
import http.client
import ipaddress
import json
import re
import socket
import ssl
from urllib.parse import urlsplit

from fastapi import HTTPException

from .core import cfg, db, decrypt, internal_origin

LOCAL_SITE = 'http://localhost:8080/local/mattermost'
LEGACY_SITE = 'http://localhost:8080/mock/mattermost'
LOCAL_SITES = (LOCAL_SITE, LEGACY_SITE)
PRIVATE = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7')))


def public_site(value):
    # Keep the stored routing instance intact when presenting its public alias.
    return LOCAL_SITE if value == LEGACY_SITE else value


def site_url(value):
    if not isinstance(value, str) or not value.isascii() or re.search(r'[\x00-\x20\x7f?#%\\]', value):
        raise ValueError('Invalid site')
    value = value.rstrip('/')
    if cfg.jarvis_mock_mattermost and value in LOCAL_SITES:
        return value
    parts = urlsplit(value)
    if (parts.scheme != 'https' or not parts.hostname
            or parts.hostname in ('localhost', 'metadata', 'metadata.google.internal')
            or parts.hostname.endswith(('.localhost', '.localdomain'))):
        raise ValueError('Invalid site')
    origin = internal_origin('https://' + parts.netloc)
    if parts.path and any(not re.fullmatch(r'[a-zA-Z0-9_~-][a-zA-Z0-9._~-]*', segment)
                          for segment in parts.path.split('/')[1:]):
        raise ValueError('Invalid site path')
    return origin.lower() + parts.path


def approved(settings):
    try:
        return bool(settings.get('site_verified') and site_url(settings['base_url']) == settings['base_url'])
    except (KeyError, ValueError):
        return False


def sites(session=None):
    query = {'org': cfg.org_id, 'platform': 'mattermost'}
    for entry in db.channel_services.find(query, session=session):
        settings = decrypt(entry['settings'])
        if approved(settings):
            yield dict(config_id=entry['_id'], base_url=public_site(settings['base_url']),
                       account=settings['username'], identity=entry['identity'])


def selected_site(config, session=None):
    selected = config.get('config_id')
    return next((site for site in sites(session) if site['config_id'] == selected), None)


def current_site(config, session=None):
    site = selected_site(config, session)
    return bool(site and config.get('base_url') == site['base_url']
                and config.get('identity') == site['identity'])


def allowed(address):
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and (ip.ipv4_mapped or ip.sixtofour or ip.teredo
            or ip.is_site_local or ip.scope_id or ip in ipaddress.ip_network('64:ff9b::/96')):
        return False
    if (ip.is_multicast or ip.is_reserved or ip.is_link_local or ip.is_loopback or ip.is_unspecified
            or str(ip) in ('168.63.129.16', 'fd00:ec2::254')):
        return False
    return ip.is_global or any(ip in network for network in PRIVATE)


def profile(site, token):
    parts = urlsplit(site)
    host = parts.hostname
    port = parts.port or 443
    # Resolve once, validate every result and connect to that exact sockaddr.
    # Keep the original host for certificate verification, SNI and HTTP Host.
    if site in LOCAL_SITES:
        targets = [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('127.0.0.1', port))]
    else:
        targets = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not targets or not all(allowed(item[4][0]) for item in targets):
            raise HTTPException(422, 'Unsupported Mattermost destination')
    family, kind, proto, _, address = targets[0]
    with socket.socket(family, kind, proto) as sock:
        sock.settimeout(10)
        sock.connect(address)
        connection = http.client.HTTPConnection(host, port, timeout=10)
        connection.auto_open = False
        try:
            connection.sock = (sock if site in LOCAL_SITES else
                               ssl.create_default_context().wrap_socket(sock, server_hostname=host))
            connection.request('GET', parts.path + '/api/v4/users/me',
                               headers={'Host': parts.netloc, 'Authorization': 'Bearer ' + token,
                                        'Connection': 'close'})
            with connection.getresponse() as response:
                if response.status in (401, 403):
                    raise HTTPException(422, 'Mattermost rejected the token')
                if response.status != 200:
                    raise ValueError('Unexpected response')
                body = response.read(1024 * 1024 + 1)
                if len(body) > 1024 * 1024:
                    raise ValueError('Oversized response')
                return json.loads(body)
        finally:
            connection.close()


def verify(base_url, token):
    try:
        site = site_url(base_url)
    except ValueError:
        raise HTTPException(422, 'Invalid Mattermost site') from None
    value = token.get_secret_value()
    if not re.fullmatch(r'[!-~]+', value):
        raise HTTPException(422, 'Invalid Mattermost token')
    try:
        account = profile(site, value)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise HTTPException(502, 'Mattermost verification unavailable') from None
    if (not isinstance(account, dict) or not isinstance(account.get('id'), str)
            or not re.fullmatch('[a-z0-9]{26}', account['id'])
            or not isinstance(account.get('username'), str) or not account['username'].strip()):
        raise HTTPException(502, 'Invalid Mattermost account response')
    if account.get('delete_at'):
        raise HTTPException(422, 'Mattermost account is inactive')
    return site, dict(user_id=account['id'], username=account['username'])
