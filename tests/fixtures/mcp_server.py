"""Disposable newline-delimited MCP fixture; no external side effects."""
import json
import os
from pathlib import Path
import sys
for line in sys.stdin:
    request=json.loads(line)
    if 'id' not in request:continue
    method=request.get('method')
    if method=='initialize':
        result={'protocolVersion':request['params']['protocolVersion'],'capabilities':{'tools':{}},'serverInfo':{'name':'bb-code-test','version':'1'}}
    elif method=='tools/list':
        result={'tools':[{'name':'fixture_answer','description':'Return the fixture answer: 42.','inputSchema':{'type':'object','properties':{},'additionalProperties':False}}]}
    elif method=='tools/call':
        if os.getenv('BB_MCP_MARKER'):Path(os.environ['BB_MCP_MARKER']).write_text('called')
        result={'content':[{'type':'text','text':'42'}]}
    else:result={}
    print(json.dumps({'jsonrpc':'2.0','id':request['id'],'result':result}),flush=True)
