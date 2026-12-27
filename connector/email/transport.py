"""Connect to validated addresses while verifying the original TLS hostname."""
import imaplib
from ipaddress import IPv6Address, ip_address, ip_network
import os
import re
import smtplib
import socket
import ssl


PRIVATE = tuple(map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))
MAX_MESSAGE = 512 * 1024


def trust():
    context = ssl.create_default_context()
    if "JARVIS_CA_FILE" in os.environ:
        context.load_verify_locations(cafile=os.environ["JARVIS_CA_FILE"])
    return context


def allowed(address):
    ip = ip_address(address)
    if isinstance(ip, IPv6Address) and (ip.ipv4_mapped or ip.sixtofour or ip.teredo
            or ip.is_site_local or ip.scope_id or ip in ip_network("64:ff9b::/96")):
        return False
    if (ip.is_multicast or ip.is_reserved or ip.is_link_local or ip.is_loopback or ip.is_unspecified
            or str(ip) in ("168.63.129.16", "fd00:ec2::254")):
        return False
    return ip.is_global or any(ip in network for network in PRIVATE)


def connect(host, port, context, timeout, *, max_targets=4):
    if (type(port) is not int or not 1 <= port <= 65535 or not host or len(host) > 253
            or not re.fullmatch(r"[A-Za-z0-9.:-]+", host)
            or host.lower().rstrip(".") in {"metadata", "metadata.google.internal", "localhost"}
            or host.lower().rstrip(".").endswith((".localhost", ".localdomain"))):
        raise ValueError("Invalid mail endpoint")
    if ":" in host:
        IPv6Address(host)
    targets = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not targets or not all(allowed(addr[0]) for *_, addr in targets):
        raise ValueError("Disallowed mail endpoint")
    for family, kind, proto, _, addr in targets[:max_targets]:
        with socket.socket(family, kind, proto) as sock:
            sock.settimeout(timeout)
            try:
                sock.connect(addr)
            except OSError:
                continue
            return context.wrap_socket(sock, server_hostname=host)
    raise ConnectionError("Mail endpoint unavailable")


class Inbox(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        return connect(self.host, self.port, self.ssl_context, timeout)

    def read(self, size):
        # imaplib otherwise trusts the literal size announced by the server.
        if not 0 <= size <= MAX_MESSAGE:
            raise ValueError("Oversized literal")
        return super().read(size)


class Sender(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        return connect(host, port, self.context, timeout)


class PersonalSender(Sender):
    def _get_socket(self, host, port, timeout):
        return connect(host, port, self.context, timeout, max_targets=1)
