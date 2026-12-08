"""Opt-in live Alderaan test: a disposable MCP tool must wait for approval."""
import json
import argparse
import runpy
import os
from pathlib import Path
import sys
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from bb_code import mcp_connections as mcp
from bb_code.opencode_runner import OpenCodeRunner,git
from bb_code.settings import AgentSettings
parser=argparse.ArgumentParser()
parser.add_argument('--live',action='store_true',help='Use Alderaan instead of a deterministic local model fixture')
args=parser.parse_args()
model_server=None
if not args.live:
    module=runpy.run_path(str(Path(__file__).resolve().parents[2]/'tests/fixtures/mcp_model_server.py'))
    model_server,model_thread=module['start']()
    os.environ['BB_TEST_MCP_MODEL_KEY']='fixture'
with tempfile.TemporaryDirectory(prefix='bb-mcp-agent-') as directory:
    base=Path(directory).resolve();root=base/'project';root.mkdir()
    os.environ['BB_CODE_DATA_DIR']=str(base/'preferences')
    os.environ['BB_MCP_MARKER']=str(base/'called')
    git(root,'init','-q');git(root,'config','user.name','Test');git(root,'config','user.email','test@localhost')
    (root/'README.md').write_text('Disposable MCP integration test\n');git(root,'add','.');git(root,'commit','-qm','fixture')
    fixture=Path(__file__).resolve().parents[2]/'tests/fixtures/mcp_server.py'
    mcp.save(root,dict(id='fixture',name='Fixture',type='local',command=[sys.executable,str(fixture)],environment=['BB_MCP_MARKER']))
    assert mcp.probe(root,'fixture')['connected']
    mcp.bind(root,dict(id='fixture',enabled=True))
    runner=OpenCodeRunner(root/'.bb/runs.json')
    settings=AgentSettings() if args.live else AgentSettings(provider='openai-compatible',api_base_url=f'http://127.0.0.1:{model_server.server_port}/v1',model='fixture',api_key_env_var='BB_TEST_MCP_MODEL_KEY')
    try:
        run=runner.start(root,'Call the MCP tool bbmcp_fixture_fixture_answer exactly once with empty arguments. Do not edit files or run shell commands. Report the numeric answer returned by this tool.',settings)
        seen=set();approved=False;deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            result=runner.store.get_run(run['id'])
            for permission in result['details'].get('permissions',[]):
                if permission['id'] in seen:continue
                seen.add(permission['id'])
                allowed=permission.get('permission','').startswith('bbmcp_fixture')
                if allowed:
                    assert not (base/'called').exists(),'MCP tool executed before approval'
                    approved=True
                runner.reply(run['id'],permission['id'],'once' if allowed else 'reject')
                print(('Approved ' if allowed else 'Rejected ')+permission.get('permission',''),flush=True)
            if result['status'] in ('completed','failed','needs_review','cancelled'):break
            time.sleep(.3)
        assert approved and (base/'called').read_text()=='called',result
        assert result['status']=='completed',result
        assert result['details']['mcp_connections']['bbmcp_fixture']=='connected'
        assert not result['files_changed'],result
        print('PASS: '+('Alderaan' if args.live else 'Deterministic model')+' discovered the MCP tool, waited for approval, called it, and completed without changing project files',flush=True)
    finally:
        runner.close()
        if model_server:model_server.shutdown();model_server.server_close();model_thread.join()
