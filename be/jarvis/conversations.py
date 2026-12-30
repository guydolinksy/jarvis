"""Read-only search of the authenticated owner's personal chat imports."""
from datetime import datetime, timezone
import re

from . import mattermost
from .core import cfg, db, decrypt, digest
from .mining import grants, identity, slack_binding

PLATFORMS = {'slack', 'mattermost', 'jabber'}
MAX_QUERY = 256
MAX_RESULTS = 8
MAX_SNIPPET = 360
SENSITIVE = re.compile(
    r'(?i)-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:bearer\s+|(?:password|passcode|api[_ -]?key|'
    r'access[_ -]?token|secret)\s*[:=]|xox[baprs]-|sk-[a-z0-9_-]{12,}|eyJ[\w-]+\.)'
)


def sources(uid):
    """A platform entitlement alone cannot restore a disconnected import."""
    allowed = grants(uid) & PLATFORMS
    result = {}
    if 'jabber' in allowed and db.alfred.find_one(
            {'org': cfg.org_id, '_id': uid, 'platform': {'$exists': False}}, {'_id': 1}):
        result[f'mining:jabber:{uid}'] = ('jabber', {})
    for platform in allowed - {'jabber'}:
        binding = db.mining.find_one({'_id': identity(uid, platform), 'org': cfg.org_id, 'uid': uid,
                                      'platform': platform}, {'config': 1, 'config_id': 1, 'continuous': 1})
        if not binding:
            continue
        config = decrypt(binding['config'])
        if platform == 'slack':
            slack_binding(binding, config)
        if platform == 'mattermost' and (binding.get('config_id') != config.get('config_id')
                                         or not mattermost.current_site(config)):
            continue
        result[f'mining:{platform}:{uid}'] = (platform, config)
    return result


def authorized(body, key, uid, source, version, platform, config):
    if not isinstance(body, dict):
        return False
    access = body.get('access')
    if (body.get('operation') != 'upsert' or body.get('source_id') != source
            or type(body.get('source_version')) is not int or body['source_version'] != version
            or not isinstance(access, dict) or access.get('resolved') is not True or access.get('users') != [uid]):
        return False
    record, origin = body.get('record_id'), body.get('provenance')
    if not isinstance(record, str) or not record or not isinstance(origin, dict):
        return False
    if 'binding' in body:
        from .record_access import import_binding
        if platform == 'jabber' or body['binding'] != import_binding(platform, config):
            return False
    if platform != 'jabber' and origin.get('channel_id') not in config['channel_ids']:
        return False
    if platform == 'slack' and origin.get('team_id') != config['team_id']:
        return False
    if platform == 'jabber':
        return key == digest(cfg.org_id, source, body['grant_epoch'], record)
    if platform == 'mattermost' and origin.get('delete_at'):
        return False
    return key == digest(cfg.org_id, source, body['grant_epoch'], config.get('config_id'), record)


def snippet(content, terms):
    if not isinstance(content, str) or not content:
        return None
    # Avoid cutting a credential in half at an excerpt boundary.
    if SENSITIVE.search(content):
        return None
    match = terms.search(content)
    if not match:
        return None
    start = max(0, min(match.start() - 100, len(content) - MAX_SNIPPET))
    excerpt = content[start:start + MAX_SNIPPET]
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in excerpt).split())


def citation(platform, key, origin):
    result = {'source': platform, 'reference': digest('conversation-citation', key)[:16]}
    # Allow only typed, bounded citation fields. Arbitrary upload metadata
    # and internal source IDs must never become model instructions.
    if platform == 'slack':
        author = origin.get('user')
        if isinstance(author, str) and re.fullmatch('[UW][A-Z0-9]{1,63}', author):
            result['participant_id'] = author
        stamp = origin.get('ts')
        if isinstance(stamp, str) and re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,6})?', stamp):
            result['date'] = datetime.fromtimestamp(float(stamp), timezone.utc).isoformat()
    elif platform == 'mattermost':
        author = origin.get('user_id')
        if isinstance(author, str) and re.fullmatch('[a-z0-9]{26}', author):
            result['participant_id'] = author
        stamp = origin.get('create_at')
        if type(stamp) is int and 0 < stamp < 10**13:
            result['date'] = datetime.fromtimestamp(stamp / 1000, timezone.utc).isoformat()
    elif platform == 'jabber':
        stamp = origin.get('timestamp')
        if isinstance(stamp, str) and len(stamp) <= 40:
            try:
                parsed = datetime.fromisoformat(stamp)
                if parsed.tzinfo:
                    result['date'] = parsed.astimezone(timezone.utc).isoformat()
            except (ValueError, OverflowError):
                pass
    return result
