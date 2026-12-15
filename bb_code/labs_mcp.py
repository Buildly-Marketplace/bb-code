"""Small read-only MCP stdio worker. Blocks on stdin; no timers or listeners."""
from __future__ import annotations
import json
import os
import sys
from .labs_client import fetch

VERSIONS = {'2024-11-05','2025-03-26','2025-06-18'}
SCHEMA = {'type':'object','properties':{
    'product_id':{'type':'string','description':'Labs product ID; defaults to the linked product.'},
    'limit':{'type':'integer','minimum':1,'maximum':100,'default':25},
    'offset':{'type':'integer','minimum':0,'maximum':1000000,'default':0}},'additionalProperties':False}
TOOLS = [
    {'name':'labs_products','description':'Read one page of Labs products and their repository links. No automatic cloning.', 'inputSchema':SCHEMA},
    {'name':'labs_work_items','description':'Read one page of features, issues, punchlist items, or tasks for a Labs product. Follow next_offset; feature/issue pages may have no matches.',
     'inputSchema':{**SCHEMA,'properties':{**SCHEMA['properties'],'kind':{'type':'string','enum':['features','issues','punchlist','tasks']}},'required':['kind']}},
    {'name':'labs_repositories','description':'Read repository URLs from one page of Labs product metadata. Does not clone or execute anything.', 'inputSchema':SCHEMA},
]
for tool in TOOLS:
    tool['annotations'] = {'readOnlyHint':True,'destructiveHint':False,'idempotentHint':True,'openWorldHint':True}


def call(name: str, args: dict):
    tool = next((t for t in TOOLS if t['name']==name),None)
    if not tool: raise ValueError('Unknown Labs tool.')
    if not isinstance(args,dict) or set(args) - set(tool['inputSchema']['properties']):
        raise ValueError('Invalid Labs tool arguments.')
    kind = {'labs_products':'products','labs_repositories':'repositories'}.get(name,args.get('kind'))
    if name=='labs_work_items' and kind not in {'features','issues','punchlist','tasks'}:
        raise ValueError('Choose features, issues, punchlist, or tasks.')
    return fetch(os.getenv('LABS_BASE_URL','https://productlabs.app'),os.getenv('LABS_API_TOKEN',''),kind,
                 args.get('product_id',os.getenv('BUILDLY_PRODUCT_UUID','')),args.get('limit',25),args.get('offset',0))


def main():
    initialized = False
    negotiated = False
    while True:
        line = sys.stdin.buffer.readline(65537)
        if not line: return
        if len(line)>65536: return  # Bound malformed input without buffering indefinitely.
        identifier = None
        try:
            message = json.loads(line)
        except (ValueError,UnicodeError):
            print(json.dumps({'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Invalid JSON'}}),flush=True)
            continue
        if not isinstance(message,dict) or message.get('jsonrpc')!='2.0' or not isinstance(message.get('method'),str):
            print(json.dumps({'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid request'}}),flush=True)
            continue
        method = message['method'];identifier = message.get('id');params = message.get('params',{})
        if 'id' not in message:
            if method=='notifications/initialized' and negotiated: initialized=True
            continue
        result = None;error = None
        if not isinstance(params,dict): error={'code':-32602,'message':'Parameters must be an object'}
        elif method=='initialize':
            version=params.get('protocolVersion')
            result={'protocolVersion':version if isinstance(version,str) and version in VERSIONS else '2025-06-18',
                    'capabilities':{'tools':{}},'serverInfo':{'name':'buildly-labs-lite','version':'1.0.0'}}
            negotiated=True
        elif method=='ping': result={}
        elif not initialized: error={'code':-32000,'message':'Initialize the MCP connection first'}
        elif method=='tools/list': result={'tools':TOOLS}
        elif method=='tools/call':
            try:
                data=call(params.get('name'),params.get('arguments',{}))
                result={'content':[{'type':'text','text':json.dumps(data)}]}
            except ValueError as exc:
                result={'isError':True,'content':[{'type':'text','text':str(exc)}]}
            except Exception:
                result={'isError':True,'content':[{'type':'text','text':'Labs request could not be completed.'}]}
        else: error={'code':-32601,'message':'Method not found'}
        print(json.dumps({'jsonrpc':'2.0','id':identifier,**({'error':error} if error else {'result':result})}),flush=True)


if __name__=='__main__': main()
