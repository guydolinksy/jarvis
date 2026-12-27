"""Address-pinned Mattermost HTTP transport."""
import http.client
import ipaddress
import json
import socket
import ssl
from urllib.parse import urlsplit

PRIVATE = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7')))


class UnsupportedDestination(Exception):
    pass


class Rejected(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


def allowed(address):
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and (ip.ipv4_mapped or ip.sixtofour or ip.teredo
            or ip.is_site_local or ip.scope_id or ip in ipaddress.ip_network('64:ff9b::/96')):
        return False
    if (ip.is_multicast or ip.is_reserved or ip.is_link_local or ip.is_loopback or ip.is_unspecified
            or str(ip) in ('168.63.129.16', 'fd00:ec2::254')):
        return False
    return ip.is_global or any(ip in network for network in PRIVATE)


def request(site, path, token=None, data=None, *, local):
    parts = urlsplit(site)
    host = parts.hostname
    port = parts.port or 443
    # Resolve once, validate every result and connect to that exact sockaddr.
    # Keep the original host for certificate verification, SNI and HTTP Host.
    if local:
        targets = [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('127.0.0.1', port))]
    else:
        targets = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not targets or not all(allowed(item[4][0]) for item in targets):
            raise UnsupportedDestination
    family, kind, proto, _, address = targets[0]
    with socket.socket(family, kind, proto) as sock:
        sock.settimeout(10)
        sock.connect(address)
        connection = http.client.HTTPConnection(host, port, timeout=10)
        connection.auto_open = False
        try:
            connection.sock = (sock if local else
                               ssl.create_default_context().wrap_socket(sock, server_hostname=host))
            headers = {'Host': parts.netloc, 'Connection': 'close', 'Content-Type': 'application/json'}
            if token:
                headers['Authorization'] = 'Bearer ' + token
            connection.request('GET' if data is None else 'POST', parts.path + '/api/v4/' + path,
                               body=json.dumps(data) if data is not None else None, headers=headers)
            with connection.getresponse() as response:
                if response.status not in (200, 201):
                    raise Rejected(response.status)
                body = response.read(1024 * 1024 + 1)
                if len(body) > 1024 * 1024:
                    raise ValueError('Oversized response')
                return json.loads(body), response.getheader('Token')
        finally:
            connection.close()
