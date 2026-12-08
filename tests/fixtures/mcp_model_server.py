"""Deterministic OpenAI-compatible model fixture for MCP approval integration."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading


def start():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            tools=payload.get('tools',[])
            name=next((t['function']['name'] for t in tools if 'fixture_answer' in t['function']['name']),None)
            if not name:
                self.send_error(400,'MCP tool missing from model request');return
            answered=any(m.get('role')=='tool' for m in payload['messages'])
            delta={'role':'assistant','content':'The fixture answer is 42.'} if answered else {'role':'assistant','tool_calls':[{'index':0,'id':'call_fixture','type':'function','function':{'name':name,'arguments':'{}'}}]}
            chunks=[{'id':'fixture','object':'chat.completion.chunk','model':'fixture','choices':[{'index':0,'delta':delta,'finish_reason':None}]},
                    {'id':'fixture','object':'chat.completion.chunk','model':'fixture','choices':[{'index':0,'delta':{},'finish_reason':'stop' if answered else 'tool_calls'}],'usage':{'prompt_tokens':20,'completion_tokens':5}}]
            raw=(''.join('data: '+json.dumps(chunk)+'\n\n' for chunk in chunks)+'data: [DONE]\n\n').encode()
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    return server,thread
