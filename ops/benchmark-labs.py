"""Measure cold MCP startup and idle RSS/CPU without contacting Labs.

Run: python ops/benchmark-labs.py [worker command and arguments...]
"""
import json
import os
import subprocess
import sys
import time

command = sys.argv[1:] or [sys.executable, '-m', 'bb_code.labs_mcp']
start = time.perf_counter()
env = {**os.environ,'LABS_API_TOKEN':''}
proc = subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=env)
try:
    proc.stdin.write(json.dumps({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}})+'\n');proc.stdin.flush()
    assert json.loads(proc.stdout.readline())['result']['serverInfo']['name']=='buildly-labs-lite'
    ready_ms = round((time.perf_counter()-start)*1000,1)
    def sample():
        fields=subprocess.check_output(['ps','-p',str(proc.pid),'-o','rss=','-o','time='],text=True).split()
        return {'rss_kib':int(fields[0]),'cpu_time':fields[1]}
    before=sample();time.sleep(2);after=sample()
    print(json.dumps({'command':command,'startup_ms':ready_ms,'idle_sample_seconds':2,'before':before,'after':after,'network_requests':0},indent=2))
finally:
    proc.stdin.close()
    try:proc.wait(timeout=5)
    except subprocess.TimeoutExpired:proc.kill();proc.wait()
