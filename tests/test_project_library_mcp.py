from pathlib import Path
import json
import os
import sys
import pytest
from bb_code import project_library as library, mcp_connections as mcp
from bb_code.opencode_runner import runtime_config, PERMISSIONS
from bb_code.settings import AgentSettings, save_settings


def test_multiple_groups_default_and_removal_keep_folders(tmp_path):
    clients=tmp_path/'clients';brands=tmp_path/'brands';clients.mkdir();brands.mkdir()
    a=library.update({'path':str(clients),'label':'Clients'})['roots'][0]
    data=library.update({'path':str(brands),'label':'Brands','default':True})
    assert len(data['roots'])==2 and data['default']!=a['id']
    library.update({'action':'default','id':a['id']})
    assert library.read()['default']==a['id']
    data=library.update({'action':'remove','id':a['id']})
    assert clients.is_dir() and len(data['roots'])==1


def test_organization_blocks_escape_overwrite_and_root_moves(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'old.txt').write_text('keep')
    library.organize(root,{'action':'mkdir','path':'src/components'})
    library.organize(root,{'action':'move','path':'old.txt','destination':'src/new.txt'})
    assert (root/'src/new.txt').read_text()=='keep'
    (root/'other.txt').write_text('other')
    for payload in [dict(action='mkdir',path='../escape'),dict(action='mkdir',path='.git/objects'),dict(action='move',path='other.txt',destination='src/new.txt'),dict(action='move',path='src',destination='src/components/nested')]:
        with pytest.raises(ValueError):library.organize(root,payload)
    library.update({'path':str(tmp_path),'label':'All'})
    with pytest.raises(ValueError,match='open project'):
        library.organize(root,dict(scope=str(tmp_path),action='move',path='project',destination='renamed'))
    (root/'link').symlink_to(tmp_path)
    with pytest.raises(ValueError):library.organize(root,dict(action='mkdir',path='link/escape'))
    assert (root/'other.txt').read_text()=='other'


def test_mcp_inherits_closest_group_and_project_override(tmp_path):
    group=tmp_path/'client';root=group/'project';root.mkdir(parents=True)
    library.update({'path':str(group),'label':'Client'})
    mcp.save(root,dict(id='buildly',name='Buildly',type='remote',url='https://example.test/mcp',token_env='BUILDLY_MCP_TOKEN'))
    mcp.bind(root,dict(id='buildly',scope=str(group),enabled=True))
    assert mcp.catalog(root)['servers'][0]['enabled']
    mcp.bind(root,dict(id='buildly',enabled=False))
    assert not mcp.runtime_servers(root)
    mcp.bind(root,dict(id='buildly',inherit=True))
    assert mcp.runtime_servers(root)['bbmcp_buildly']['url']=='https://example.test/mcp'
    assert mcp.runtime_environment(root)['BUILDLY_MCP_URL']=='https://example.test/mcp'
    unrelated=tmp_path/'other';unrelated.mkdir()
    assert not mcp.runtime_servers(unrelated)


def test_buildly_existing_endpoint_and_secret_separation(tmp_path,monkeypatch):
    monkeypatch.delenv('BUILDLY_MCP_URL',raising=False)
    save_settings(tmp_path,AgentSettings(buildly_mcp_url='https://existing.test/mcp'))
    assert mcp.catalog(tmp_path)['servers'][0]['url']=='https://existing.test/mcp'
    mcp.bind(tmp_path,dict(id='buildly',enabled=True))
    monkeypatch.setenv('BUILDLY_MCP_TOKEN','fixture-secret')
    config=runtime_config(AgentSettings(),tmp_path)
    assert config['mcp']['bbmcp_buildly']['headers']['Authorization']=='Bearer fixture-secret'
    assert 'fixture-secret' not in json.dumps(mcp.catalog(tmp_path))
    assert 'fixture-secret' not in (mcp.data_directory()/'mcp-connections.json').read_text()
    assert PERMISSIONS['*']=='ask'


def test_mcp_templates_validation_and_commands(tmp_path):
    with pytest.raises(ValueError):mcp.bind(tmp_path,dict(id='buildly',enabled=True))
    for url in ['file:///etc/passwd','https://user:secret@example.test/mcp','https://example.test/mcp?key=secret']:
        with pytest.raises(ValueError):mcp.save(tmp_path,dict(name='Server',url=url))
    mcp.save(tmp_path,dict(id='fixture',name='Local fixture',type='local',command=[sys.executable,'server.py'],environment=['BUILDLY_MCP_URL']))
    mcp.bind(tmp_path,dict(id='fixture',enabled=True))
    assert mcp.runtime_servers(tmp_path)['bbmcp_fixture']['command']==[sys.executable,'server.py']
    with pytest.raises(ValueError):mcp.bind(tmp_path,dict(id='fixture',scope='/not-a-saved-root',enabled=True))


@pytest.mark.skipif(not os.getenv('BB_TEST_MCP_RUNTIME'),reason='Opt-in pinned runtime MCP handshake')
def test_real_runtime_discovers_stdio_tools(tmp_path):
    server=Path(__file__).parent/'fixtures/mcp_server.py'
    mcp.save(tmp_path,dict(id='fixture',name='Local fixture',type='local',command=[sys.executable,str(server.resolve())]))
    result=mcp.probe(tmp_path,'fixture')
    assert result['connected'],result


def test_model_preparation_preserves_mcp_without_writing_tokens(tmp_path,monkeypatch):
    import threading
    from types import SimpleNamespace
    from bb_code.opencode_runner import OpenCodeRunner
    runner=OpenCodeRunner(tmp_path/'.bb/runs.json')
    config={'mcp':{'bbmcp_buildly':{'headers':{'Authorization':'Bearer private-token'}}}}
    def spawn(control,command,**kwargs):
        kwargs['stdout'].write(json.dumps({'mcp':{},'model':'prepared-model'}).encode())
        return SimpleNamespace(poll=lambda:0,returncode=0)
    monkeypatch.setattr(runner,'_spawn',spawn)
    monkeypatch.setattr(runner,'_stop_process',lambda control:None)
    try:
        result=runner._prepare_model(AgentSettings(),config,tmp_path/'prepare',{'stop':threading.Event()})
        assert result['mcp']==config['mcp']
        assert not (tmp_path/'prepare/model-profile.json').exists()
    finally:runner.close()


@pytest.mark.skipif(not os.getenv('BB_TEST_MCP_RUNTIME'),reason='Opt-in pinned runtime HTTP MCP handshake')
def test_real_runtime_discovers_http_tools_with_bearer(tmp_path,monkeypatch):
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    import threading
    observed=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            observed.append(self.headers.get('Authorization'))
            message=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if 'id' not in message:
                self.send_response(202);self.send_header('Content-Length','0');self.end_headers();return
            method=message['method']
            result={'tools':[]} if method=='tools/list' else {'protocolVersion':message['params']['protocolVersion'],'capabilities':{'tools':{}},'serverInfo':{'name':'http-fixture','version':'1'}}
            raw=json.dumps({'jsonrpc':'2.0','id':message['id'],'result':result}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def do_GET(self):self.send_error(405)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        monkeypatch.setenv('BB_FIXTURE_TOKEN','fixture-bearer')
        mcp.save(tmp_path,dict(id='httpfixture',name='HTTP fixture',url=f'http://127.0.0.1:{server.server_port}/mcp',token_env='BB_FIXTURE_TOKEN'))
        result=mcp.probe(tmp_path,'httpfixture')
        assert result['connected'],result
        assert observed and set(observed)=={'Bearer fixture-bearer'}
    finally:server.shutdown();server.server_close();thread.join()
