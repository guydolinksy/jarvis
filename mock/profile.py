"""Local Mattermost Team OAuth bridge. Only /authorize is browser-facing."""
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import parse_qs, urlencode, urlsplit

CALLBACKS = {
    f'http://localhost:8080/local/mattermost/{action}/gitlab/complete'
    for action in ('signup', 'login')
}


class Profile(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Requests can contain OAuth state.
        pass

    def authorize(self, query):
        params = parse_qs(query, keep_blank_values=True)
        if (params.get('client_id') != ['mattermost-local']
                or params.get('scope') != ['read_user']
                or params.get('response_type') != ['code']
                or len(params.get('state', [])) != 1 or not params['state'][0]
                or len(params.get('redirect_uri', [])) != 1
                or params['redirect_uri'][0] not in CALLBACKS):
            return self.send_error(400)
        args = dict(response_type='code', client_id='mattermost-local',
                    redirect_uri=params['redirect_uri'][0], scope='openid profile email',
                    state=params['state'][0])
        if 'code_challenge' in params:
            if params.get('code_challenge_method') != ['S256']:
                return self.send_error(400)
            args.update(code_challenge=params['code_challenge'][0], code_challenge_method='S256')
        self.send_response(302)
        self.send_header('Location', '/mock/dex/auth?' + urlencode(args))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == '/authorize':
            return self.authorize(url.query)
        auth = self.headers.get('Authorization', '')
        if self.path != '/user' or not auth.lower().startswith('bearer '):
            return self.send_error(401)
        conn = HTTPConnection('dex', 5556, timeout=8)
        try:
            conn.request('GET', '/mock/dex/userinfo', headers={'Authorization': auth})
            response = conn.getresponse()
            if response.status != 200:
                return self.send_error(401)
            data = json.loads(response.read(65536))
            if not isinstance(data, dict) or not all(
                isinstance(data.get(k), str) and data[k].strip()
                for k in ('sub', 'preferred_username', 'email', 'name')
            ):
                return self.send_error(403)
            username = data['preferred_username']
            profile = dict(id=int(sha256(data['sub'].encode()).hexdigest()[:13], 16),
                           username='jarvis-owner' if username == 'admin' else username,
                           name=data['name'], email=data['email'], state='active')
            body = json.dumps(profile).encode()
        except (OSError, ValueError, HTTPException):
            return self.send_error(502)
        finally:
            conn.close()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


ThreadingHTTPServer(('0.0.0.0', 8000), Profile).serve_forever()
