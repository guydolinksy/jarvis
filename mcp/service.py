"""Stateless MCP transport for Jarvis personal credentials."""
from functools import partial
import hashlib
import json
import os
import re

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from tools import catalog, dispatch
from turns import resolve_turn

VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26')
ORG = os.getenv('ORG_ID', 'default')
ORIGIN = os.getenv('LIBRECHAT_URL', '').rstrip('/')
TOOLS_URL = os.environ['JARVIS_URL'].rstrip('/') + '/internal/tools'
mongo = MongoClient(os.environ['MONGO_URL'], connect=False, tz_aware=True, retryReads=False,
                    retryWrites=False, timeoutMS=5000)
app = FastAPI(openapi_url=None, redirect_slashes=False)


@app.get('/health')
def health():
    return {'status': 'ok'}


def principal(request: Request):
    origins = request.headers.getlist('origin')
    if origins and (not ORIGIN or origins != [ORIGIN]):
        raise HTTPException(403, 'Untrusted chat caller')
    headers = request.headers.getlist('authorization')
    match = re.fullmatch(r'(?i:Bearer) ([A-Za-z0-9_-]{43})', headers[0]) if len(headers) == 1 else None
    if not match:
        raise HTTPException(401, 'Invalid personal credential', headers={'WWW-Authenticate': 'Bearer'})
    token = match[1]
    digest = hashlib.sha256(token.encode('ascii')).hexdigest()
    try:
        row = mongo.jarvis.mcp_credentials.find_one(
            {'org': ORG, 'digest': digest, 'active': True}, {'owner': 1})
    except PyMongoError:
        raise HTTPException(503, 'Credential store unavailable') from None
    if (not row or not isinstance(row['_id'], str) or not row['_id']
            or not isinstance(row.get('owner'), str) or not re.fullmatch('[0-9a-f]{24}', row['owner'])):
        raise HTTPException(401, 'Invalid personal credential', headers={'WWW-Authenticate': 'Bearer'})
    return token, {'uid': row['_id'], 'owner': row['owner'], 'org': ORG}


def tools(identity, operation, **params):
    token, binding = identity
    try:
        response = httpx.post(TOOLS_URL, headers={'Authorization': 'Bearer ' + token},
                              json={**binding, 'operation': operation, **params},
                              timeout=120, follow_redirects=False, trust_env=False)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict):
                if operation == 'list' and isinstance(data.get('tools'), list):
                    return data['tools']
                if operation == 'call' and 'output' in data:
                    return data['output']
        elif 400 <= response.status_code < 500:
            data = response.json()
            detail = data.get('detail') if isinstance(data, dict) else None
            if isinstance(detail, str):
                raise HTTPException(response.status_code, detail)
    except (httpx.HTTPError, ValueError):
        pass
    raise HTTPException(502, 'Tool service unavailable. Do not retry.')


@app.post('/api/mcp')
def rpc(request: Request, message: dict, identity=Depends(principal)):
    envelope = {'jsonrpc': '2.0', 'id': message.get('id')}

    def error(code, reason):
        return {**envelope, 'error': {'code': code, 'message': reason}}

    method = message.get('method')
    params = message.get('params', {})
    if message.get('jsonrpc') != '2.0' or not isinstance(method, str) or not isinstance(params, dict):
        return error(-32600, 'Invalid request')
    if 'id' not in message:
        return Response(status_code=202)
    if method == 'initialize':
        version = params.get('protocolVersion')
        result = dict(protocolVersion=version if version in VERSIONS else VERSIONS[0],
                      capabilities={'tools': {'listChanged': False}},
                      serverInfo={'name': 'jarvis', 'version': '1.0.0', 'title': 'Assistant tools'},
                      instructions='See the installed skills for guidance on using these tools.')
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': catalog(tools(identity, 'list'))}
    elif method == 'tools/call':
        name = params.get('name')
        arguments = params.get('arguments', {})
        if not isinstance(name, str) or not name:
            return error(-32602, 'Unknown tool')
        if not isinstance(arguments, dict):
            return error(-32602, 'Invalid arguments')
        try:
            output = dispatch(name, arguments, partial(tools, identity, 'call'),
                              partial(resolve_turn, mongo.jarvis, identity[1], request.headers))
            result = {'content': [{'type': 'text', 'text': json.dumps(output, ensure_ascii=False)}]}
        except HTTPException as exc:
            if exc.detail == 'Unknown tool':
                return error(-32602, exc.detail)
            result = {'isError': True, 'content': [{'type': 'text', 'text': exc.detail}]}
    else:
        return error(-32601, 'Method not found')
    return {**envelope, 'result': result}
