"""Admin-selected Mattermost sites and current owner bindings."""
import re
from urllib.parse import urlsplit

from . import intervals
from .core import cfg, db, decrypt, internal_origin

LOCAL_SITE = 'http://localhost:8080/local/mattermost'
LEGACY_SITE = 'http://localhost:8080/mock/mattermost'
LOCAL_SITES = (LOCAL_SITE, LEGACY_SITE)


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
        intervals.settings('mattermost', entry)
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
