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
from bb_code.run_panel import get_run_panel
get_run_panel(root / '.bb/runs.json').start_run('Legacy bookkeeping task', 'local')
class AdviceClient:
    def list_models(self): return ['qwen3.5:9b', 'fixture-cloud-model']
    def generate(self, prompt): return 'Fixture advice only'
monkey.setattr('bb_code.web_ui.model_client', lambda settings: AdviceClient())
server=ThreadingHTTPServer(('127.0.0.1',18799),_make_handler(WorkspaceSession(root)))
print('UI http://127.0.0.1:18799',flush=True)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    from bb_code.opencode_runner import close_runner
    close_runner(root)
    server.server_close()
