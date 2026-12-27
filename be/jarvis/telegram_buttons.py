"""One encrypted, versioned keyboard for each Telegram onboarding post."""
from datetime import timedelta
import secrets

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import telegram
from .core import cfg, db, decrypt, digest, encrypt, mongo, now
from .identity import directory_email, standalone

LIFETIME = timedelta(hours=24)
BATCH = 100
NUMERIC = '^' + telegram.ID + '$'


class Post(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    revision: str = Field(min_length=1, max_length=128)
    bot_id: str = Field(pattern=NUMERIC)
    chat_id: str = Field(pattern=NUMERIC)
    message_id: str = Field(pattern=NUMERIC)
    callback_data: str = Field(pattern='^[A-Za-z0-9_-]{44}$')


class Click(Post):
    sender: str = Field(pattern=NUMERIC)
    callback_id: str = Field(pattern='^[A-Za-z0-9_-]{1,128}$')


def invalid():
    raise HTTPException(403, 'Telegram action unavailable')


def issue(job, account, peer, skills, session):
    if not skills:
        return []
    key = job['service']
    row = db.channel_routes.find_one({'org': cfg.org_id, 'platform': 'telegram', '_id': key},
                                     {'since': 1}, session=session)
    tokens = []
    for start in range(0, len(skills), BATCH):
        # The first half locates one post's keyboard. Each action has an
        # independent secret in the second half, even for duplicate names.
        prefix = secrets.token_urlsafe(16)
        buttons = [dict(text=skill['name'], callback_data=prefix + secrets.token_urlsafe(16))
                   for skill in skills[start:start + BATCH]]
        db.telegram_keyboards.insert_one(dict(_id=digest(prefix), org=cfg.org_id, config_id=key, uid=job['uid'],
            account=digest(account, row['since']), peer=digest(peer), buttons=encrypt(buttons),
            version=0, expires=now() + LIFETIME), session=session)
        tokens.extend(button['callback_data'] for button in buttons)
    return tokens


def process(platform, config_id, data, operation):
    from .channels import Inbound, accept_inbound, service_key, trusted

    if platform != 'telegram' or data.chat_id == data.bot_id:
        invalid()
    if isinstance(data, Click) and data.sender != data.chat_id:
        invalid()
    key = service_key(platform, config_id)

    def update(session):
        row = db.channel_routes.find_one(key, session=session)
        entry = db.channel_services.find_one(key, session=session)
        if not row or not entry:
            invalid()
        policy, settings = decrypt(row['policy']), decrypt(entry['settings'])
        if (not trusted(platform, settings) or policy['config_id'] != config_id
                or policy['platform'] != platform or policy['instance'] != telegram.INSTANCE
                or settings['bot_id'] != data.bot_id or policy['account'] != data.bot_id):
            invalid()
        if row['revision'] != data.revision:
            raise HTTPException(409, 'Refresh service configuration')
        selector = {'_id': digest(data.callback_data[:22]), 'org': cfg.org_id, 'config_id': config_id,
                    'account': digest(data.bot_id, row['since']), 'peer': digest(data.chat_id),
                    'expires': {'$gt': now()}}
        keyboard = db.telegram_keyboards.find_one(selector, session=session)
        if not keyboard:
            invalid()
        uid = keyboard['uid']
        email = directory_email(uid, session)
        if ((not email and not standalone(uid, session))
                or not db.enrollments.find_one({'org': cfg.org_id, '_id': uid}, {'_id': 1}, session=session)
                or not telegram.linked(config_id, data.bot_id, uid, email, session, peer=data.chat_id)):
            invalid()
        buttons = decrypt(keyboard['buttons'])
        selected = next((button for button in buttons
                         if secrets.compare_digest(button['callback_data'], data.callback_data)), None)
        if not selected:
            invalid()
        post = digest(data.message_id)
        if operation == 'bind':
            if selected != buttons[0] or keyboard.get('message_id', post) != post:
                invalid()
            if 'message_id' not in keyboard:
                db.telegram_keyboards.update_one(selector, {'$set': {
                    'message_id': post, 'expires': now() + LIFETIME}}, session=session)
            return None
        if keyboard.get('message_id') != post:
            invalid()
        accepted = False
        version = keyboard['version']
        if operation == 'click' and 'used' not in selected:
            callback = digest(data.callback_id)
            if any(button.get('used') == callback for button in buttons):
                invalid()
            # Serialize clicks on this post before writing any inbox records.
            # A rejected turn aborts this transaction, leaving the action usable.
            selected['used'] = callback
            selector.update(version=version, message_id=post, expires={'$gt': now()})
            changed = db.telegram_keyboards.update_one(selector, {'$set': {'buttons': encrypt(buttons)},
                                                                 '$inc': {'version': 1}}, session=session)
            if not changed.matched_count:
                invalid()
            # The trusted name is a normal turn even when it resembles a command.
            message = Inbound(revision=data.revision, instance=telegram.INSTANCE, sender=data.sender,
                              members=[data.bot_id, data.sender], channel_id=data.chat_id,
                              message_id=data.message_id, occurred_at=now().isoformat(), text=selected['text'])
            try:
                result = accept_inbound(message, platform, config_id, callback=callback)(session, row, policy, {})
            except HTTPException as exc:
                if exc.status_code == 409:
                    invalid()
                raise
            if result != {'status': 'accepted'}:
                invalid()
            version += 1
            accepted = True
        return dict(accepted=accepted, version=version, buttons=[b for b in buttons if 'used' not in b])

    with mongo.start_session() as session:
        return session.with_transaction(update)
