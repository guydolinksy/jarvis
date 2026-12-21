"""Adapt Dex UserInfo to the GitLab OAuth profile used by Mattermost Team."""
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json


class Profile(BaseHTTPRequestHandler):
    def do_GET(self):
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
            if data.get('email_verified') is not True or not data['sub']:
                return self.send_error(403)
            profile = dict(id=int(sha256(data['sub'].encode()).hexdigest()[:13], 16),
                           username='jarvis-owner' if data['preferred_username'] == 'admin' else data['preferred_username'], name=data['name'],
                           email=data['email'], state='active')
            body = json.dumps(profile).encode()
        except (OSError, ValueError, KeyError):
            return self.send_error(502)
        finally:
            conn.close()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


ThreadingHTTPServer(('0.0.0.0', 8000), Profile).serve_forever()
