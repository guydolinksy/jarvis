from urllib.parse import urlsplit


def http_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname
            or parsed.username is not None or parsed.port == 0 or '#' in url
            or '\\' in url or any(c.isspace() or ord(c) < 32 for c in url)):
        raise ValueError('Expected an HTTP or HTTPS URL without userinfo or fragment')
    return url.rstrip('/')
