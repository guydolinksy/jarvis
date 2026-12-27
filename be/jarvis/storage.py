"""Private text objects for verified Jarvis owners."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import unicodedata

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .core import cfg, db, decrypt, digest
from .identity import canonical as canonical_person, canonical_email

MAX_BYTES = 1024 * 1024
ETAG = r'^"[a-zA-Z0-9._-]{1,128}"$'


class File(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    path: str = Field(max_length=1024)


class Directory(File):
    path: str = Field(default='', max_length=1024)


class Write(File):
    content: str = Field(max_length=MAX_BYTES)
    if_match: str | None = Field(default=None, pattern=ETAG)
    create_only: bool = False


TOOLS = {
    'storage_list': (Directory, 'List immediate files as {path, last_modified} with ISO 8601 UTC timestamps '
                     'ending in Z and directories as path strings. Paths are owner-relative. Omit path for root.'),
    'storage_read': (File, 'Read a private UTF-8 file and its etag. Only found=false means missing.'),
    'storage_write': (Write, 'Save UTF-8 text up to 1 MiB. Use create_only for new files or if_match with the exact read etag for updates.'),
    'storage_delete': (File, 'Delete a single private file by relative path.'),
}


def schema(name):
    model, description = TOOLS[name]
    return dict(name=name, description=description, inputSchema=model.model_json_schema(),
                annotations={'readOnlyHint': name in ('storage_list', 'storage_read')})


def canonical(path, directory=False):
    invalid = HTTPException(422, 'Expected a relative private storage path')
    if (path.startswith('/') or any(c in path for c in ('\\', '%', ':'))
            or any(unicodedata.category(c).startswith('C') for c in path)
            or unicodedata.normalize('NFKC', path) != path):
        raise invalid
    parts = []
    for part in path.split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            if not parts:
                raise invalid
            parts.pop()
        elif part != part.strip():
            raise invalid
        else:
            parts.append(part)
    if not directory and (not parts or path.split('/')[-1] in ('', '.', '..')):
        raise invalid
    return '/'.join(parts)


def root(uid):
    person = db.people.find_one({'_id': uid, 'org': cfg.org_id})
    if not person or not canonical_person(person):
        raise HTTPException(403, 'Invalid storage owner')
    if person['source'] == 'telegram':
        username = 'telegram/' + decrypt(person['telegram_peer'])
    else:
        # Escape the escape marker too. No separator, URL escape or IAM wildcard
        # can enter the prefix, even if present in the original local part.
        email = canonical_email(person)
        username = ''.join(chr(c) if c in b'abcdefghijklmnopqrstuvwxyz0123456789@.+_-' else f'~{c:02x}'
                           for c in email.encode('utf-8'))
    return f'{digest(cfg.org_id)}/{username}/'


def session_policy(prefix):
    partition = cfg.jarvis_s3_role_arn.split(':')[1] if cfg.jarvis_s3_role_arn else 'aws'
    bucket = f'arn:{partition}:s3:::{cfg.jarvis_s3_bucket}'
    return json.dumps({'Version': '2012-10-17', 'Statement': [
        {'Effect': 'Allow', 'Action': ['s3:ListBucket'], 'Resource': [bucket],
         'Condition': {'StringLike': {'s3:prefix': [prefix + '*']}}},
        {'Effect': 'Allow', 'Action': ['s3:GetObject', 's3:PutObject', 's3:DeleteObject'],
         'Resource': [bucket + '/' + prefix + '*']},
    ]}, separators=(',', ':'))


@contextmanager
def store(prefix):
    from boto3.session import Session
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    if not (cfg.jarvis_s3_endpoint and cfg.jarvis_s3_access_key and cfg.jarvis_s3_secret_key
            and cfg.jarvis_s3_region):
        raise HTTPException(503, 'Private storage unavailable')
    session = Session()
    endpoint = dict(endpoint_url=cfg.jarvis_s3_endpoint, region_name=cfg.jarvis_s3_region)
    options = dict(retries={'total_max_attempts': 1}, connect_timeout=5, read_timeout=20)
    try:
        # RustFS signs AssumeRole with the IAM user's key and requires no AWS role ARN.
        role = dict(RoleArn=cfg.jarvis_s3_role_arn, RoleSessionName='jarvis-storage') if cfg.jarvis_s3_role_arn else {}
        sts_endpoint = cfg.jarvis_s3_sts_endpoint or cfg.jarvis_s3_endpoint
        with closing(session.client(
                'sts', endpoint_url=sts_endpoint, region_name=cfg.jarvis_s3_region,
                config=Config(parameter_validation=bool(role), **options),
                aws_access_key_id=cfg.jarvis_s3_access_key.get_secret_value(),
                aws_secret_access_key=cfg.jarvis_s3_secret_key.get_secret_value())) as sts:
            tokens = sts.assume_role(DurationSeconds=900, Policy=session_policy(prefix), **role)['Credentials']
        if not all(tokens.get(k) for k in ('AccessKeyId', 'SecretAccessKey', 'SessionToken')):
            raise ValueError('Incomplete owner credentials')
        config = Config(signature_version='s3v4', s3={'addressing_style': 'path'},
                        request_checksum_calculation='when_required', **options)
        with closing(session.client(
                's3', **endpoint, config=config, aws_access_key_id=tokens['AccessKeyId'],
                aws_secret_access_key=tokens['SecretAccessKey'],
                aws_session_token=tokens['SessionToken'])) as s3:
            yield s3
    except ClientError as exc:
        error = exc.response.get('Error', {}).get('Code')
        if error in ('PreconditionFailed', 'ConditionalRequestConflict', '412', '409'):
            raise HTTPException(409, 'Storage conflict. Read again and reconcile before saving.') from None
        raise HTTPException(503, 'Private storage unavailable') from None
    except (BotoCoreError, OSError, ValueError, KeyError):
        raise HTTPException(503, 'Private storage unavailable') from None


def listing(s3, base, path):
    prefix = base + (path + '/' if path else '')
    files, directories = [], []
    for page in s3.get_paginator('list_objects_v2').paginate(
            Bucket=cfg.jarvis_s3_bucket, Prefix=prefix, Delimiter='/'):
        for field, key in (('Contents', 'Key'), ('CommonPrefixes', 'Prefix')):
            for entry in page.get(field, []):
                name = entry[key]
                if name == prefix:
                    continue
                directory = field == 'CommonPrefixes'
                leaf = name[len(prefix):].removesuffix('/') if directory else name[len(prefix):]
                if (not name.startswith(prefix) or not leaf or '/' in leaf or canonical(leaf) != leaf):
                    raise ValueError('Invalid storage listing')
                relative = name[len(base):].removesuffix('/')
                if directory:
                    directories.append(relative)
                    continue
                modified = entry['LastModified']
                if not isinstance(modified, datetime) or modified.utcoffset() is None:
                    raise ValueError('Invalid storage timestamp')
                timestamp = modified.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
                files.append(dict(path=relative, last_modified=timestamp))
    return dict(path=path, files=files, directories=directories)


def read(s3, key, path):
    from botocore.exceptions import ClientError

    try:
        result = s3.get_object(Bucket=cfg.jarvis_s3_bucket, Key=key)
    except ClientError as exc:
        if exc.response.get('Error', {}).get('Code') == 'NoSuchKey':
            return dict(path=path, found=False)
        if exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode') != 403:
            raise
        # Prefix-restricted ListBucket can turn missing GETs into AccessDenied.
        # Only a complete authorized listing can establish absence in this case.
        for page in s3.get_paginator('list_objects_v2').paginate(Bucket=cfg.jarvis_s3_bucket, Prefix=key):
            if any(item['Key'] == key for item in page.get('Contents', [])):
                raise
            if page.get('IsTruncated') is False:
                return dict(path=path, found=False)
        raise
    with closing(result['Body']) as body:
        if result['ContentLength'] > MAX_BYTES:
            raise HTTPException(413, 'File exceeds 1 MiB')
        data = body.read(MAX_BYTES + 1)
        if len(data) != result['ContentLength']:
            raise ValueError('Incomplete storage read')
        return dict(path=path, found=True, content=data.decode('utf-8'), etag=result['ETag'])


def call(uid, name, args):
    try:
        request = TOOLS[name][0].model_validate(args)
    except ValidationError:
        raise HTTPException(422, 'Invalid storage arguments') from None
    directory = name == 'storage_list'
    path = canonical(request.path, directory)
    base = root(uid)
    key = base + path
    if len(key.encode()) + int(directory and bool(path)) > 1024:
        raise HTTPException(422, 'Storage path too long')
    with store(base) as s3:
        if directory:
            return listing(s3, base, path)
        if name == 'storage_read':
            return read(s3, key, path)
        if name == 'storage_delete':
            s3.delete_object(Bucket=cfg.jarvis_s3_bucket, Key=key)
            return dict(path=path, deleted=True)
        conditions = {}
        if 'if_match' in args:
            if request.create_only or request.if_match is None:
                raise HTTPException(422, 'Supply one valid write condition')
            conditions['IfMatch'] = request.if_match
        elif request.create_only:
            conditions['IfNoneMatch'] = '*'
        data = request.content.encode('utf-8')
        if len(data) > MAX_BYTES:
            raise HTTPException(413, 'File exceeds 1 MiB')
        result = s3.put_object(Bucket=cfg.jarvis_s3_bucket, Key=key, Body=data,
                               ContentType='text/plain; charset=utf-8', **conditions)
        return dict(path=path, etag=result['ETag'], written=True)


def remove_owner(uid):
    """Run after revocation and before final removal of the canonical person."""
    if not (cfg.jarvis_s3_endpoint or cfg.jarvis_s3_access_key or cfg.jarvis_s3_secret_key):
        return
    prefix = root(uid)
    with store(prefix) as s3:
        # Restart from the first remaining key after deletion, without a stale cursor.
        while True:
            page = s3.list_objects_v2(Bucket=cfg.jarvis_s3_bucket, Prefix=prefix)
            entries = page.get('Contents', [])
            if not entries:
                if page.get('IsTruncated'):
                    raise ValueError('Incomplete storage cleanup')
                return
            objects = [{'Key': entry['Key']} for entry in entries]
            if any(not item['Key'].startswith(prefix) for item in objects):
                raise ValueError('Invalid storage listing')
            result = s3.delete_objects(Bucket=cfg.jarvis_s3_bucket, Delete={'Objects': objects})
            if result.get('Errors') or len(result.get('Deleted', [])) != len(objects):
                raise ValueError('Incomplete storage cleanup')
