from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit,parse_qs
import pytest
from bb_code import labs, labs_client, providers, mcp_connections


@pytest.fixture
def labs_api():
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            parsed=urlsplit(self.path);calls.append((parsed.path,parse_qs(parsed.query),dict(self.headers)))
            if self.headers.get('Authorization') != 'Bearer fixture-token':
                self.send_response(401);self.end_headers();self.wfile.write(b'private auth failure');return
            if parsed.path.endswith('/products'):
                data=[{'uuid':'p1','organization_uuid':'org1','organization_name':'Alpha','name':'Fixture product','metadata':{'github_repo_url':'https://github.com/example/repo'}},
                      {'uuid':'p2','organization_uuid':'org2','organization_name':'Beta','name':'Other product'}]
            elif parsed.path.endswith('/backlog'):
                data=[{'uuid':'f1','type':'feature','title':'Add <script>bad()</script> export','description':'Export rows'},
                      {'uuid':'i1','type':'issue','title':'Fix saving','github_issue_url':'https://github.com/example/repo/issues/42'}]
            elif parsed.path.endswith('/punchlist'): data=[{'id':'pl1','product_uuid':'p1','title':'Fix toolbar'}]
            else: data=[{'uuid':'t1','title':'Prepare launch'}]
            body=json.dumps({'data':data,'meta':{'has_more':not parsed.path.endswith('/products'),'total':50}}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield f'http://127.0.0.1:{server.server_port}',calls
    server.shutdown();server.server_close();thread.join()


def test_labs_api_read_only_page_filter_and_repo_links(labs_api):
    base,calls=labs_api
    products=labs_client.fetch(base,'fixture-token','products')
    assert products['items'][0]['repositories']==['https://github.com/example/repo']
    features=labs_client.fetch(base,'fixture-token','features','p1',25,25)
    assert [x['id'] for x in features['items']]==['f1']
    assert features['next_offset']==50 and features['filtered_page']
    assert calls[-1][1]=={'limit':['25'],'offset':['25'],'product_id':['p1'],'product_uuid':['p1']}
    assert labs_client.fetch(base,'fixture-token','issues','p1')['items'][0]['id']=='i1'
    assert labs_client.fetch(base,'fixture-token','punchlist','p1')['items'][0]['id']=='pl1'
    assert labs_client.fetch(base,'fixture-token','tasks','p1')['items'][0]['id']=='t1'
    assert 'private' not in str(pytest.raises(ValueError, labs_client.fetch, base,'bad-token','products').value)
    with pytest.raises(ValueError,match='Select a product'): labs_client.fetch(base,'fixture-token','tasks')
    for bad in [True,0,101,'25']:
        with pytest.raises(ValueError): labs_client.fetch(base,'fixture-token','products',limit=bad)


def test_url_and_repository_safety():
    for url in ['http://labs.buildly.io','https://user:pass@labs.buildly.io','https://labs.buildly.io?token=secret','https://labs.buildly.io/not-api']:
        with pytest.raises(ValueError): labs_client.base_url(url)
    assert labs_client.base_url('https://labs.buildly.io/api/v1/')=='https://labs.buildly.io'
    assert not labs_client.repositories({'metadata':{'github_repo_url':'javascript:alert(1)'}})
    assert not labs_client.repositories({'repository_url':'https://host/repo?token=secret'})


def test_labs_no_redirect_and_response_limits(monkeypatch):
    assert labs_client.NoRedirect().redirect_request(None,None,302,'',{},'https://elsewhere') is None
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read1(self,n): return b'x'*n
    class Opener:
        def open(self,*args,**kwargs): return Response()
    monkeypatch.setattr(labs_client,'build_opener',lambda *args:Opener())
    monkeypatch.setattr(labs_client,'MAX_RESPONSE',100)
    with pytest.raises(ValueError,match='exceeds'): labs_client.get_json('https://labs.buildly.io','x','products',{})


def test_labs_opt_in_config_secret_isolation_and_runtime(tmp_path,monkeypatch):
    monkeypatch.delenv('LABS_API_TOKEN',raising=False)
    monkeypatch.setattr(providers,'_keychain',lambda: type('FakeKeychain',(),{'get_password':lambda *args:None})())
    monkeypatch.setattr(providers,'credential',lambda provider,env='':providers._SESSION_KEYS.get(provider,''))
    root=tmp_path/'repo';root.mkdir();other=tmp_path/'other';other.mkdir()
    assert labs.runtime_server(root)=={}
    labs.save(root,{'base_url':'https://labs.buildly.io','product_id':'p1','enabled':True})
    labs.key(root,{'key':'fixture-token','remember':False})
    data=labs.config(root)
    assert data['credential_available'] and 'fixture-token' not in json.dumps(data)
    assert 'fixture-token' not in (providers.data_directory()/'labs.json').read_text()
    runtime=labs.runtime_server(root)['buildly_labs']
    assert runtime['environment']['LABS_API_TOKEN']=='fixture-token'
    assert runtime['environment']['BUILDLY_PRODUCT_UUID']=='p1'
    assert labs.runtime_server(other)=={}
    assert 'buildly_labs' in mcp_connections.runtime_servers(root)
    labs.save(root,{'base_url':'https://other.example','product_id':'','enabled':False})
    assert not labs.config(root)['credential_available']
    assert labs.runtime_server(root)=={}
    labs.save(root,{'base_url':'https://labs.buildly.io','enabled':False})
    labs.key(root,{'remove':True})


def test_real_stdio_lifecycle_no_network_until_tool_call(labs_api):
    base,calls=labs_api
    env={**os.environ,'LABS_BASE_URL':base,'LABS_API_TOKEN':'fixture-token','BUILDLY_PRODUCT_UUID':'p1'}
    command=json.loads(os.environ['BB_LABS_TEST_COMMAND']) if os.getenv('BB_LABS_TEST_COMMAND') else [sys.executable,'-m','bb_code.labs_mcp']
    proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=env)
    def send(method,params=None,identifier=1):
        proc.stdin.write(json.dumps({'jsonrpc':'2.0','id':identifier,'method':method,'params':params or {}})+'\n');proc.stdin.flush()
        return json.loads(proc.stdout.readline())
    try:
        assert 'error' in send('tools/list')
        assert send('initialize',{'protocolVersion':'2025-06-18'})['result']['protocolVersion']=='2025-06-18'
        proc.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n');proc.stdin.flush()
        assert len(send('tools/list')['result']['tools'])==3
        assert calls==[]
        result=send('tools/call',{'name':'labs_work_items','arguments':{'kind':'punchlist'}})['result']
        assert 'pl1' in result['content'][0]['text'] and len(calls)==1
        result=send('tools/call',{'name':'labs_products','arguments':{'access_token':'do-not-accept'}})['result']
        assert result['isError'] and 'do-not-accept' not in json.dumps(result)
        assert send('tools/call',{'name':'delete_issue','arguments':{}})['result']['isError']
    finally:
        proc.stdin.close();proc.wait(timeout=5)
        if proc.poll() is None:proc.kill()
    assert proc.returncode==0


def test_disabled_labs_never_looks_up_credentials(tmp_path,monkeypatch):
    monkeypatch.setenv('LABS_BASE_URL','not configured yet')
    def forbidden(*args,**kwargs): raise AssertionError('Disabled integration accessed credentials')
    monkeypatch.setattr(providers,'credential',forbidden)
    assert labs.runtime_server(tmp_path)=={}


@pytest.mark.skipif(not os.getenv('BB_TEST_MCP_RUNTIME'),reason='Opt-in pinned OpenCode MCP handshake')
def test_real_opencode_discovers_labs_tools(tmp_path):
    mcp_connections.save(tmp_path,{'id':'labstest','name':'Labs fixture','type':'local',
        'command':[sys.executable,'-m','bb_code.labs_mcp']})
    assert mcp_connections.probe(tmp_path,'labstest')['connected']


def test_hosted_labs_credential_alias(monkeypatch):
    monkeypatch.delenv('LABS_API_TOKEN', raising=False)
    monkeypatch.delenv('LABS_API_KEY', raising=False)
    legacy = 'https://labs.buildly.io'
    hosted = 'https://productlabs.app/api/v1'
    custom = 'https://productlabs.app.example.org'
    monkeypatch.setattr(providers, '_SESSION_KEYS', {
        labs._account(legacy): 'existing', labs._account(custom): 'private'})
    assert labs._token(hosted) == 'existing'
    assert labs._token(custom) == 'private'
    monkeypatch.setenv('LABS_API_KEY', 'alias')
    assert labs._token(hosted) == labs._token(legacy) == 'alias'
    assert labs._token(custom) == 'private'
    monkeypatch.setenv('LABS_API_TOKEN', 'explicit')
    assert labs._token(hosted) == 'explicit'


def test_manager_token_file_only_for_hosted_sites(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(providers, 'credential', lambda *args: '')
    monkeypatch.delenv('LABS_API_KEY', raising=False)
    token = tmp_path / '.buildly' / 'token'
    token.parent.mkdir()
    token.write_text('fixture-token\n')
    assert labs._token('https://labs.buildly.io') == 'fixture-token'
    assert labs._token('https://productlabs.app/api/v1') == 'fixture-token'
    assert not labs._token('https://custom.example')
    token.write_text('bad\nheader')
    assert not labs._token('https://productlabs.app')


@pytest.mark.parametrize('base,dual', [('https://labs.buildly.io', True),
                                      ('https://productlabs.app', True),
                                      ('https://custom.example', False)])
def test_manager_auth_headers(monkeypatch, base, dual):
    from io import BytesIO

    class Peer:
        def open(self, request, timeout):
            headers = {k.lower(): v for k, v in request.header_items()}
            assert headers['authorization'] == 'Bearer fixture-token'
            assert headers.get('x-api-token') == ('fixture-token' if dual else None)
            return BytesIO(b'{}')

    monkeypatch.setattr(labs_client, 'build_opener', lambda *args: Peer())
    assert labs_client.get_json(base, 'fixture-token', 'products', {}) == {}


def test_organization_options():
    rows = [
        {'organization_uuid': '12345678-1234-5678-1234-567812345678', 'organization_name': 'Org A'},
        {'organization_uuid': '87654321-4321-4321-4321-432187654321', 'organization_name': 'Org B'},
        {'organization_uuid': '12345678-1234-5678-1234-567812345678', 'organization_name': ''},
        {'organization_uuid': ''},
        {'organization_uuid': '12345678-1234-5678-1234-567812345678'},
        {'organization_uuid': '87654321-4321-4321-4321-432187654321', 'organization_name': 'Org B'},
    ]

    expected = [
        {'id': '12345678-1234-5678-1234-567812345678', 'name': 'Org A'},
        {'id': '87654321-4321-4321-4321-432187654321', 'name': 'Org B'},
        {'id': '', 'name': 'Unspecified'},
    ]

    assert labs.organization_options(rows) == expected


def test_folder_organization_binding(tmp_path, labs_api, monkeypatch):
    base, _ = labs_api
    monkeypatch.setenv('LABS_API_TOKEN', 'fixture-token')
    labs.save(tmp_path, {'base_url': base})
    query = {'kind': 'products', 'group_by_organization': True}
    assert labs.browse(tmp_path, query)['items'] == []
    page = labs.browse(tmp_path, dict(query, organization_id='org2'))
    assert [row['id'] for row in page['items']] == ['p2']
    link = dict(product_id='p2', organization_id='org2')
    labs.save(tmp_path, link)
    with pytest.raises(ValueError, match='selected organization'):
        labs.save(tmp_path, dict(link, organization_id='org1'))
    assert labs.config(tmp_path)['organization_id'] == 'org2'
    assert labs.config(tmp_path)['product_id'] == 'p2'
    assert not labs.config(tmp_path/'other')['organization_id']
    assert not labs.save(tmp_path, {'product_id': ''})['organization_id']
