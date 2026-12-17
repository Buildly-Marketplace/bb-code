"""Interactive ProductLabs sign-in. Public native client, one pending login per backend."""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener
import webbrowser

from .labs_client import NoRedirect

ISSUER = 'https://productlabs.app'
CLIENT_ID = 'buildly-code'
PORT = 18798
SCOPES = 'products backlog'
_lock = threading.RLock()
_pending = None
_access = ''
_expiry = 0
_state = 'idle'


def token():
    global _access, _state
    with _lock:
        if _access and time.monotonic() >= _expiry:
            _access = ''
            _state = 'expired'
        return _access


def status():
    with _lock:
        token()
        return _state


def sign_out():
    global _pending, _access, _state
    with _lock:
        _pending = None
        _access = ''
        _state = 'idle'


def _exchange(code, verifier, redirect):
    form = urlencode(dict(grant_type='authorization_code', client_id=CLIENT_ID,
                          code=code, code_verifier=verifier, redirect_uri=redirect))
    request = Request(ISSUER + '/oauth/token', data=form.encode(), headers={'Accept': 'application/json'})
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        data = json.loads(response.read(32769))
    value = data['access_token']
    if (not isinstance(value, str) or not value or len(value) > 4096 or not value.isascii()
            or not value.isprintable() or ' ' in value or data['token_type'].lower() != 'bearer'
            or set(data.get('scope', SCOPES).split()) != set(SCOPES.split())):
        raise ValueError('Unexpected OAuth response')
    ttl = min(int(data['expires_in']), 86400)
    if ttl <= 0:
        raise ValueError('Expired OAuth response')
    return value, time.monotonic() + ttl


class _Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Do not put authorization codes in logs.

    def do_POST(self):
        # ProductLabs can return a 307 after its consent form. The code
        # and state are still in the redirect query, never in the form.
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            size = -1
        if not 0 <= size <= 16384 or self.headers.get('Transfer-Encoding'):
            self.send_error(400)
            return
        self.rfile.read(size)
        self.do_GET()

    def do_GET(self):
        global _pending, _state, _access, _expiry
        url = urlsplit(self.path)
        args = parse_qs(url.query)
        flow = self.server
        if (self.headers.get('Host') != flow.address or url.path != '/oauth/callback'
                or args.get('state') != [flow.nonce]):
            self.send_error(400, 'Invalid sign-in callback')
            return
        with _lock:
            if _pending is not flow or time.monotonic() >= flow.deadline:
                self.send_error(410)
                return
        result = 'denied'
        if 'error' not in args and len(args.get('code', [])) == 1:
            try:
                access, expiry = _exchange(args['code'][0], flow.verifier, flow.redirect)
                result = 'signed_in'
            except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError):
                result = 'failed'
        with _lock:
            if _pending is not flow:
                self.send_error(410)
                return
            if result == 'signed_in':
                _access, _expiry = access, expiry
            _pending, _state = None, result
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        self.wfile.write(b'Signed in. Return to Buildly Code.' if result == 'signed_in'
                         else b'Sign-in did not complete. Return to Buildly Code to try again.')


def _serve(flow):
    global _pending, _state
    with flow:
        while True:
            with _lock:
                if _pending is not flow:
                    return
                if time.monotonic() >= flow.deadline:
                    _pending, _state = None, 'expired'
                    return
            flow.handle_request()


class _Loopback(HTTPServer):
    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(3)
        return sock, address


def start():
    global _pending, _state
    with _lock:
        if _pending or token():
            raise ValueError('Cancel the current sign-in or sign out first.')
        try:
            flow = _Loopback(('127.0.0.1', PORT), _Callback)
        except OSError:
            raise ValueError('Buildly callback port is busy. Close other sign-ins and retry.') from None
        flow.timeout = 0.25
        flow.deadline = time.monotonic() + 300
        flow.address = '127.0.0.1:' + str(flow.server_port)
        flow.redirect = 'http://' + flow.address + '/oauth/callback'
        flow.nonce = secrets.token_urlsafe(32)
        flow.verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest()).decode().rstrip('=')
        query = urlencode(dict(client_id=CLIENT_ID, response_type='code', redirect_uri=flow.redirect,
                               state=flow.nonce, scope=SCOPES, code_challenge_method='S256',
                               code_challenge=challenge))
        _pending, _state = flow, 'pending'
        threading.Thread(target=_serve, args=(flow,), daemon=True).start()
    try:
        # Encode the whole local destination once. Otherwise the login handler
        # sees the OAuth fields after the first ampersand as login arguments.
        destination = "/oauth/authorize?" + query
        if webbrowser.open(ISSUER + "/auth/login?" + urlencode({"next": destination})):
            return
    except (OSError, webbrowser.Error):
        pass
    sign_out()
    raise ValueError('Could not open your default browser.')
