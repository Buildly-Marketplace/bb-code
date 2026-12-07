import sys,os,runpy,tempfile
from pathlib import Path
sys.path.insert(0,os.getcwd())
import pytest
from bb_code.web_ui import WorkspaceSession,_make_handler
from http.server import ThreadingHTTPServer
fixtures=runpy.run_path('tests/test_opencode_runner.py')
tmp=Path(tempfile.mkdtemp(prefix='bb-ui-smoke-')).resolve()
monkey=pytest.MonkeyPatch()
fixtures['fake_binary'].__wrapped__(tmp,monkey)
root=fixtures['repo'].__wrapped__(tmp)
from bb_code.run_panel import get_run_panel
get_run_panel(root / '.bb/runs.json').start_run('Legacy bookkeeping task', 'local')
class AdviceClient:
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
