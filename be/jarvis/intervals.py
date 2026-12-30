"""Validate service timing independently of encrypted credentials and identity."""
from collections import defaultdict
from datetime import timedelta
import re

from fastapi import HTTPException

from .core import cfg, db, decrypt, now

CHAT = {'slack', 'mattermost', 'teams', 'jabber', 'telegram'}
SYNC_PLATFORMS = {'email', 'graph', 'slack', 'mattermost'}
FIELDS = {'poll_interval_seconds', 'sync_interval_seconds'}


class ContractError(HTTPException):
    def __init__(self, detail, code=409):
        super().__init__(code, detail)


def config_id(platform, value, code=409):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{32}', value):
        raise ContractError(f'{platform} config_id must contain 32 lowercase hexadecimal characters.', code)
    return value


def limits(platform):
    fields = {}
    if platform in CHAT or platform == 'email':
        fields['poll_interval_seconds'] = 20 if platform == 'telegram' else 120
    if platform in SYNC_PLATFORMS:
        fields['sync_interval_seconds'] = 86400
    return fields


def validate(platform, values, *, partial=False, code=409):
    bounds = limits(platform)
    for key in FIELDS.intersection(values) - bounds.keys():
        raise ContractError(f'{platform} does not accept {key}.', code)
    result = {}
    for key, maximum in bounds.items():
        if key not in values:
            if partial:
                continue
            raise ContractError(f'{platform} requires {key}.', code)
        value = values[key]
        if type(value) is not int or not 1 <= value <= maximum:
            raise ContractError(f'{platform} {key} must be an integer from 1 to {maximum}.', code)
        result[key] = value
    return result


def settings(platform, row):
    config_id(platform, row.get('_id'))
    return validate(platform, row)


def service(platform, selected, session=None):
    key = config_id(platform, selected)
    row = db.channel_services.find_one({'org': cfg.org_id, 'platform': platform, '_id': key}, session=session)
    if not row:
        raise ContractError(f'{platform} config_id does not identify an available service.')
    settings(platform, row)
    return row


def slack_account(entry):
    from .channels import slack_credentials
    settings('slack', entry)
    account = decrypt(entry['settings'])
    if not slack_credentials(account):
        raise ContractError('Slack requires both bot and app credentials.')
    return dict(config_id=entry['_id'], name=entry['name'], team_id=account['team_id'], account=account['user_id'])


def slack_sites():
    for entry in db.channel_services.find({'org': cfg.org_id, 'platform': 'slack'}):
        yield slack_account(entry)


def slack_site(team, selected, session=None):
    site = slack_account(service('slack', selected, session))
    if site['team_id'] != team:
        raise ContractError('Slack config_id does not match the selected team_id.')
    return selected


def sync_seconds(platform, selected, session=None):
    return service(platform, selected, session)['sync_interval_seconds']


def due(platform, session=None):
    # Recalculate only recurring waits. Leases, continuations and retries keep independent deadlines.
    stamp = now()
    groups = defaultdict(list)
    keys = []
    for site in db.channel_services.find({'org': cfg.org_id, 'platform': platform},
                                         {field: 1 for field in FIELDS}, session=session):
        try:
            seconds = settings(platform, site)['sync_interval_seconds']
        except ContractError:
            # Leave this ID outside keys so its claim reports the validation error
            # without preventing other configurations from scheduling work.
            continue
        groups[seconds].append(site['_id'])
        keys.append(site['_id'])
    clauses = [{'next_sync_from': {'$exists': False}, 'due': {'$lte': stamp}},
               # Surface a broken scheduled binding at claim time, before any provider operation.
               {'next_sync_from': {'$exists': True}, 'config_id': {'$nin': keys}}]
    for seconds, selected in groups.items():
        clauses.append({'config_id': {'$in': selected}, 'next_sync_from': {'$lte': stamp - timedelta(seconds=seconds)}})
    return {'$or': clauses}
