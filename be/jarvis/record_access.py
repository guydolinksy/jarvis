"""Reauthorize the bound RustFS original before search or chronological delivery."""
from hashlib import sha256
import json

from jarvis_common.codec import normalize_email

from . import alfred, conversations, mail, mining
from .core import cfg, db, decrypt, digest
from .identity import directory_email


def import_binding(platform, config):
    fields = {'slack': ('team_id', 'user_id'), 'mattermost': ('config_id', 'identity', 'user_id'),
              'email': ('config_id', 'imap_host', 'imap_port', 'username')}
    return digest(platform, *(config.get(k) for k in fields[platform]))


class Access:
    def __init__(self, uid):
        self.uid = uid
        self.chats = conversations.sources(uid)
        self.email = directory_email(uid)
        self.mailboxes = {}
        self.gaps = set()
        allowed = mining.grants(uid)
        self.devices = set(db.alfred_devices.distinct('_id', {'org': cfg.org_id, 'uid': uid,
            'created_at': {'$exists': True}, 'expires': {'$exists': False}}))
        self.outlook = 'outlook' in allowed and bool(db.alfred.find_one({
            'org': cfg.org_id, '_id': mining.identity(uid, 'outlook'), 'uid': uid, 'platform': 'outlook'}))
        for row in db.mining.find({'org': cfg.org_id, 'uid': uid}, {'config': 1, 'config_id': 1,
                                                                   'platform': 1, 'status': 1}):
            platform = row['platform']
            if row['status'] == 'failed':
                self.gaps.add('import_failed')
            if platform != 'email':
                if f'mining:{platform}:{uid}' not in self.chats:
                    self.gaps.add('import_unavailable')
                continue
            config = decrypt(row['config'])
            site = row.get('config_id')
            if ('email' not in allowed or config.get('config_id') != site
                    or row['_id'] != mail.connection_id(uid, site) or not mail.current_binding(uid, config)):
                self.gaps.add('import_unavailable')
                continue
            # Match the IMAP collector's mailbox identity, including the endpoint.
            scope = sha256(json.dumps([site, config['imap_host'], config['imap_port'],
                                       config['username']]).encode()).hexdigest()
            self.mailboxes[scope] = config

    def source(self, row, body):
        uid, key = self.uid, row['_id']
        acl = body.get('access') or {}
        if (row['org'] != cfg.org_id or uid not in row['users'] or acl.get('resolved') is not True
                or not isinstance(acl.get('users'), list) or uid not in acl['users']
                or not isinstance(body.get('content'), str) or not isinstance(body.get('provenance'), dict)):
            return None
        source, record = body['source_id'], body['record_id']
        private = row['users'] == [uid] and acl['users'] == [uid]
        if source.startswith('alfred:'):
            device = source.removeprefix('alfred:')
            if private and record == key and device in self.devices and alfred.paired(uid, device):
                return 'alfred'
            return None
        if body.get('operation') != 'upsert' or body.get('source_version') != row['version']:
            return None
        if source.startswith('mining:'):
            if not private:
                return None
            if source in self.chats:
                platform, config = self.chats[source]
                if conversations.authorized(body, key, uid, source, row['version'], platform, config):
                    return platform
            elif source == f'mining:outlook:{uid}' and self.outlook and self.email:
                if (normalize_email(body['provenance'].get('mailbox')) == self.email
                        and key == digest(cfg.org_id, source, body['grant_epoch'], record)):
                    return 'outlook'
            elif source == f'mining:email:{uid}':
                config = self.mailboxes.get(record.partition(':')[0])
                if (config and key == digest(cfg.org_id, source, body['grant_epoch'], config['config_id'], record)
                        and body.get('binding') == import_binding('email', config)):
                    return 'email'
            return None
        if key != digest(cfg.org_id, source, record):
            return None
        graph = [g for g in cfg.graph_sources if g.source_id == source]
        if graph or body.get('graph_binding'):
            if len(graph) == 1 and graph[0].user_id == uid and private:
                binding = digest(graph[0].tenant, graph[0].client_id, uid)
                if (body.get('graph_binding') == binding and db.scrapers.find_one(
                        {'_id': digest(cfg.org_id, source), 'uid': uid, 'binding': binding})):
                    return 'graph'
            return None
        if any(source in producer.sources for producer in cfg.producers):
            return 'producer'
        return None
