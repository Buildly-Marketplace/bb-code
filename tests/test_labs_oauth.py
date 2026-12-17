import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from bb_code import labs, labs_oauth as oauth


@pytest.fixture
def login(monkeypatch, tmp_path):
    oauth.sign_out()
    urls = []
    monkeypatch.setattr(oauth.webbrowser, 'open', lambda url: urls.append(url) or True)
    monkeypatch.setattr(oauth, 'PORT', 0)
    monkeypatch.setattr(labs, '_read', lambda: {'base_url':oauth.ISSUER, 'projects':{}})
    monkeypatch.setenv('LABS_API_TOKEN', 'fallback')
    assert labs.oauth(tmp_path, {'action':'start'})['oauth'] == 'pending'
    assert urls[0].startswith('https://productlabs.app/auth/login?')
    login_query = parse_qs(urlsplit(urls[0]).query)
    assert list(login_query) == ['next']
    destination = urlsplit(login_query['next'][0])
    assert not destination.netloc and destination.path == '/oauth/authorize'
    args = {k:v[0] for k,v in parse_qs(destination.query).items()}
    assert args['client_id'] == 'buildly-code' and args['response_type'] == 'code'
    assert args['redirect_uri'].startswith('http://127.0.0.1:')
    assert args['scope'] == 'products backlog' and args['code_challenge_method'] == 'S256'
    assert 'code_verifier' not in args
    yield args
    oauth.sign_out()


@pytest.mark.parametrize('method', ['GET', 'POST'])
def test_login_then_products_and_issues(login, tmp_path, monkeypatch, method):
    from io import BytesIO
    class Transport:
        def open(self, req, timeout):
            assert req.full_url == oauth.ISSUER + '/oauth/token'
            form = parse_qs(req.data.decode())
            assert form['code'] == ['one-use'] and 'client_secret' not in form
            assert form['redirect_uri'] == [login['redirect_uri']]
            digest = hashlib.sha256(form['code_verifier'][0].encode()).digest()
            assert base64.urlsafe_b64encode(digest).decode().rstrip('=') == login['code_challenge']
            return BytesIO(json.dumps(dict(token_type='Bearer', access_token='oauth-value',
                                           expires_in=3600, scope='products backlog')).encode())
    monkeypatch.setattr(oauth, 'build_opener', lambda *args: Transport())
    url = login['redirect_uri']
    assert requests.get(url, params=dict(state='wrong', code='bad'), timeout=3).status_code == 400
    assert oauth.status() == 'pending'
    response = requests.request(method, url, params=dict(state=login['state'],code='one-use'), timeout=3)
    assert response.ok and 'oauth-value' not in response.text
    assert labs.config(tmp_path)['oauth'] == 'signed_in'
    assert 'oauth-value' not in json.dumps(labs.config(tmp_path))
    def fetch(base, token, kind, product, *args):
        assert token == 'oauth-value' and base == oauth.ISSUER
        return {'items':[{'id':'p1' if kind=='products' else product + '-issue'}]}
    monkeypatch.setattr(labs, 'fetch', fetch)
    product = labs.browse(tmp_path, {})['items'][0]['id']
    assert labs.browse(tmp_path, {'kind':'issues','product_id':product})['items'][0]['id']=='p1-issue'
    assert labs._token('https://custom.example') == 'fallback'
    assert labs.oauth(tmp_path, {'action':'logout'})['oauth'] == 'idle'
    assert labs._token(oauth.ISSUER) == 'fallback'


def test_denied(login):
    requests.get(login['redirect_uri'],params=dict(state=login['state'],error='access_denied'),timeout=3)
    assert oauth.status() == 'denied' and not oauth.token()


def test_cancel(login):
    with pytest.raises(ValueError):
        oauth.start()
    oauth.sign_out()
    assert oauth.status() == 'idle' and not oauth.token()


def test_expiry(monkeypatch):
    monkeypatch.setattr(oauth, '_access', 'old')
    monkeypatch.setattr(oauth, '_expiry', 0)
    monkeypatch.setattr(oauth, '_state', 'signed_in')
    assert oauth.status() == 'expired' and not oauth.token()
