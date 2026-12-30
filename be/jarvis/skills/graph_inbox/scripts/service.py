"""Verify Exchange Online envelope, originating domain and direct service delivery."""
from datetime import datetime, timezone
from time import monotonic
from email import policy
from email.parser import HeaderParser
import re

import httpx

from jarvis import mail
from jarvis.adapters import graph
from jarvis.core import db, decrypt, mongo, now
from jarvis.graph_accounts import site
from jarvis.skills.email_delivery.scripts import inbox


def address(recipient):
    return mail.mailbox(recipient['emailAddress']['address'])


def fresh(client, token, peer, at):
    cutoff = datetime.fromisoformat(at)
    since = cutoff.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    deadline = monotonic() + 50
    first = {}
    for attempt in range(2):
        snapshot = {}
        for folder, field in [('sentitems', 'sentDateTime'), ('inbox', 'receivedDateTime')]:
            for row in graph.recent(client, token, folder, field, since):
                key = (folder, row['id'])
                if key in snapshot or monotonic() >= deadline:
                    raise ValueError('Unstable Graph history')
                snapshot[key] = row[field]
                if folder == 'inbox':
                    peers = {address(row['from']), address(row['sender'])}
                else:
                    peers = {address(item) for name in ('toRecipients', 'ccRecipients', 'bccRecipients')
                             for item in row[name]}
                if peer not in peers:
                    continue
                stamp = datetime.fromisoformat(row[field])
                if stamp > cutoff:
                    return False
                if stamp.replace(microsecond=0) == cutoff.replace(microsecond=0):
                    raise ValueError('Insufficient time precision')
        if attempt == 0:
            first = snapshot
    if first != snapshot or monotonic() >= deadline:
        raise ValueError('Unstable Graph history')
    return True


def authenticated(headers, domain):
    # Exchange Online stamps the first Authentication-Results on inbound mail.
    # Require the receiving protection host and a single exact DMARC result.
    received = headers.get('received', '')
    if not re.search(r'\bby\s+[a-z0-9.-]+\.(?:outlook\.com|outlook\.office365\.com)\s', received, re.I):
        return False
    result = headers.get('authentication-results', '').lower()
    # Require Microsoft's composite authentication as well as aligned DMARC.
    if not re.match(r'\s*(?:[a-z0-9.-]+\.protection\.outlook\.com\s*;\s*)?spf\s*=', result):
        return False
    if not result.isascii() or any(c in result for c in '"\\'):
        return False
    result = re.sub(r'\([^()]*\)', ' ', result)
    if '(' in result or ')' in result:
        return False
    composite = [part.strip() for part in result.split(';') if re.match(r'\s*compauth\b', part)]
    if len(composite) != 1 or not re.fullmatch(r'compauth=pass(?:\s+reason=\d+)?', composite[0]):
        return False
    methods = [part.strip() for part in result.split(';') if re.match(r'\s*dmarc\b', part)]
    return (len(methods) == 1 and bool(re.fullmatch(
        r'dmarc\s*=\s*pass\s+(?:action=\w+\s+)?header\.from\s*=\s*' + re.escape(domain), methods[0])))


def verified(row, username):
    lines = []
    for header in row['internetMessageHeaders']:
        value = re.sub(r'\r?\n[ \t]+', ' ', header['value'])
        if not re.fullmatch(r'[!-9;-~]+', header['name']) or '\r' in value or '\n' in value:
            return None
        lines.append(header['name'] + ': ' + value + '\n')
    headers = HeaderParser(policy=policy.default).parsestr(''.join(lines))
    if (headers.defects or row['isDraft'] or row['ccRecipients'] or row['bccRecipients']
            or any(k.lower().startswith(('list-', 'resent-', 'x-auto')) or k.lower() in {
                'auto-submitted', 'precedence', 'x-loop', 'x-beenthere', 'mailing-list',
                'x-failed-recipients', 'errors-to', 'cc', 'bcc', 'disposition-notification-to'}
                for k in headers) or headers.get_content_type() == 'multipart/report'
            or str(headers.get('Return-Path', '')).strip() == '<>'):
        return None
    sender = address(row['from'])
    local, domain = sender.split('@')
    if (sender == username or address(row['sender']) != sender
            or [address(t) for t in row['toRecipients']] != [username]
            or [address(t) for t in row['replyTo']] not in ([], [sender])
            or local.split('+')[0] in {'postmaster', 'mailer-daemon', 'noreply', 'no-reply', 'bounce', 'bounces'}
            or not authenticated(headers, domain)):
        return None
    for name, expected in [('From', sender), ('To', username), ('Sender', sender), ('Reply-To', sender)]:
        if name in ('Sender', 'Reply-To') and name not in headers:
            continue
        value, = headers.get_all(name, [])
        if value.defects or [mail.mailbox(a.addr_spec) for a in value.addresses] != [expected]:
            return None
    for name in ('Message-ID', 'In-Reply-To', 'References', 'Subject'):
        if len(headers.get_all(name, [])) > 1:
            return None
    if (str(headers['Message-ID']) != row['internetMessageId'] or row['body']['contentType'].lower() != 'text'
            or re.match(r'(?i)^(auto(mat(ic|ed))?[- ]?(reply|response)|out of office|undeliverable|delivery status notification)\b',
                        row['subject'])):
        return None
    return inbox.Message(uid=1, sender=sender, message_id=row['internetMessageId'], subject=row['subject'],
        text=row['body']['content'][:50000], in_reply_to=headers.get('In-Reply-To'),
        references=headers.get('References', '').split())


def receive(client, token, state, owner, msg):
    from fastapi import HTTPException
    if '@removed' in msg or not msg.get('receivedDateTime') or datetime.fromisoformat(msg['receivedDateTime']) <= state['inbox_start']:
        return
    try:
        row = graph.message(client, token, msg['id'])
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 404:
            return
        raise
    username = decrypt(state['mailbox'])
    try:
        message = verified(row, username)
    except (HTTPException, ValueError, KeyError, TypeError, AttributeError):
        return
    if not message or row['id'] != msg['id'] or datetime.fromisoformat(row['receivedDateTime']) <= state['inbox_start']:
        return
    def accept(session):
        if not db.scrapers.update_one({**owner, 'due': {'$gt': now()}, 'allow_send': True},
                {'$inc': {'inbox_revision': 1}}, session=session).matched_count:
            raise RuntimeError('Lost Graph mailbox')
        inbox.receive(site(state['config_id'], session), username, message, session,
                      dict(account=state['account'], binding=state['binding'], id=row['id']))
    with mongo.start_session() as session:
        session.with_transaction(accept)
