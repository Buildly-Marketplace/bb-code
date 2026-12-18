import sys,os,runpy,tempfile
from pathlib import Path
sys.path.insert(0,os.getcwd())
import pytest
from bb_code.web_ui import WorkspaceSession,_make_handler
from bb_code.http_server import WorkspaceHTTPServer as ThreadingHTTPServer
fixtures=runpy.run_path('tests/test_opencode_runner.py')
tmp=Path(tempfile.mkdtemp(prefix='bb-ui-smoke-')).resolve()
monkey=pytest.MonkeyPatch()
fixtures['fake_binary'].__wrapped__(tmp,monkey)
root=fixtures['repo'].__wrapped__(tmp)
os.environ['BB_CODE_DATA_DIR']=str(tmp/'usage')
deep=root/'src/a/b/c/d/e'
deep.mkdir(parents=True)
(deep/'deep.py').write_text('value = 1\n')
(root/'notes.txt').write_text('keep these notes\n')
(tmp/'clients').mkdir()
(tmp/'brands').mkdir()
monkey.setattr('bb_code.mcp_connections.probe',lambda root, identifier: {'status':'connected','connected':True,'output':'Fixture handshake passed'})
from bb_code import labs
labs_fixtures=runpy.run_path('tests/test_labs.py')
labs_peer=labs_fixtures['labs_api'].__wrapped__()
labs_url,_=next(labs_peer)
# Exercise the login UI and real callback listener without a hosted account.
from bb_code import labs_oauth
from urllib.parse import urlsplit, parse_qs
import requests, threading, time
def fake_browser(url):
    login = parse_qs(urlsplit(url).query)
    destination = urlsplit(login["next"][0])
    assert destination.path == "/oauth/authorize" and not destination.netloc
    query = parse_qs(destination.query)
    def consent():
        requests.post(query['redirect_uri'][0], params={'code':'fixture','state':query['state'][0]},
                      data={'approved':'true'}, timeout=5).raise_for_status()
    threading.Timer(.25, consent).start()
    return True
monkey.setattr(labs_oauth, 'PORT', 0)
monkey.setattr(labs_oauth.webbrowser, 'open', fake_browser)
monkey.setattr(labs_oauth, '_exchange', lambda *args: ('fixture-token', time.monotonic()+120))
monkey.setattr(labs, 'HOSTED', (labs_url,))
monkey.delenv('LABS_API_TOKEN', raising=False)
monkey.delenv('LABS_API_KEY', raising=False)
monkey.setattr(labs, '_token', lambda base: labs_oauth.token())
labs.save(root,{'base_url':labs_url,'enabled':False})
from bb_code import repository
monkey.setattr(repository, "github", lambda *args: [{"number":42,"title":"Fix saving","state":"CLOSED","url":"https://github.com/example/repo/issues/42"}])
from bb_code.run_panel import get_run_panel
get_run_panel(root / '.bb/runs.json').start_run('Legacy bookkeeping task', 'local')
class AdviceClient:
    def list_models(self): return ['qwen3.5:9b', 'fixture-cloud-model']
    def generate(self, prompt): return 'Fixture advice only'
monkey.setattr('bb_code.web_ui.model_client', lambda settings: AdviceClient())
port=int(os.environ.get('BB_CODE_TEST_PORT', '18799'))
server=ThreadingHTTPServer(('127.0.0.1',port),_make_handler(WorkspaceSession(root)))
print(f'UI http://127.0.0.1:{port}',flush=True)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    from bb_code.opencode_runner import close_runner
    close_runner(root)
    server.server_close()
    labs_peer.close()
