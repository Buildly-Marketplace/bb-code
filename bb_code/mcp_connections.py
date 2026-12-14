"""User-managed MCP connections, inherited folder defaults, and runtime probes."""
from __future__ import annotations
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
import requests
from .providers import data_directory, credential, _SESSION_KEYS, _keychain, SERVICE
from .settings import load_settings
from .project_library import read as project_groups
from .subprocess_entry import worker_command

LOCK = threading.RLock()


def _read():
    try:
        return json.loads((data_directory() / 'mcp-connections.json').read_text())
    except (OSError, ValueError): return {'servers':{}, 'bindings':{}}


def _write(data):
    path = data_directory() / 'mcp-connections.json'
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2))
    temporary.chmod(0o600)
    temporary.replace(path)


def _seed(data, root):
    if 'buildly' not in data['servers']:
        settings = load_settings(root)
        endpoint = os.getenv('BUILDLY_MCP_URL') or settings.buildly_mcp_url
        import shlex
        command = shlex.split(settings.buildly_mcp_local_command) if settings.buildly_mcp_local_command else []
        data['servers']['buildly'] = {'id':'buildly', 'name':'Buildly', 'type':'remote' if endpoint or not command else 'local',
            'url':endpoint or '', 'command':command, 'token_env':'BUILDLY_MCP_TOKEN', 'environment':[], 'timeout':15000}
    return data


def _effective(data, root, identifier):
    enabled = False; source = 'Disabled'
    scopes = [s for s in data['bindings'] if s == '*' or root.resolve().is_relative_to(Path(s))]
    for scope in sorted(scopes, key=lambda s: 0 if s == '*' else len(Path(s).parts)):
        if identifier in data['bindings'][scope]:
            enabled = bool(data['bindings'][scope][identifier]); source = 'All projects' if scope == '*' else scope
    return enabled, source


def catalog(root):
    with LOCK:
        data = _seed(_read(), root)
        rows = []
        for identifier, server in data['servers'].items():
            enabled, source = _effective(data, root, identifier)
            rows.append({**server, 'enabled':enabled, 'inherited_from':source,
                         'credential_available':bool(credential('mcp:'+identifier, server.get('token_env','')))})
        return {'servers':rows, 'groups':project_groups()['roots'], 'workspace':str(root.resolve())}


def save(root, payload):
    with LOCK:
        data = _seed(_read(), root)
        identifier = str(payload.get('id') or secrets.token_hex(6))
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,60}', identifier): raise ValueError('Invalid connection ID')
        old = data['servers'].get(identifier, {})
        kind = payload.get('type', old.get('type','remote'))
        if kind not in {'remote','local'}: raise ValueError('Choose remote HTTP/SSE or local stdio')
        name = str(payload.get('name', old.get('name',''))).strip()
        if not name or len(name)>100: raise ValueError('Enter a connection name')
        url = str(payload.get('url', old.get('url',''))).strip()
        if kind == 'remote':
            parsed = urlsplit(url)
            if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment or parsed.query:
                raise ValueError('Enter an HTTP(S) MCP endpoint without embedded credentials or query parameters; use a token below')
        command = payload.get('command', old.get('command',[]))
        if not isinstance(command,list) or any(not isinstance(x,str) or not x or '\0' in x for x in command):
            raise ValueError('Command must be a JSON array of arguments')
        if kind == 'local' and not command: raise ValueError('Enter a local server command')
        environment = payload.get('environment', old.get('environment',[]))
        token_env = str(payload.get('token_env',old.get('token_env',''))).strip()
        if not isinstance(environment,list) or any(not isinstance(x,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',x) for x in environment):
            raise ValueError('Environment must be a list of variable names, not secret values')
        if token_env and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',token_env): raise ValueError('Invalid token environment variable')
        timeout = int(payload.get('timeout',15000))
        if not 1000 <= timeout <= 60000: raise ValueError('Timeout must be between 1000 and 60000 ms')
        data['servers'][identifier] = {'id':identifier,'name':name,'type':kind,'url':url if kind=='remote' else '',
            'command':command if kind=='local' else [],'token_env':token_env,'environment':environment,'timeout':timeout}
        _write(data)
        return catalog(root)


def bind(root, payload):
    with LOCK:
        data = _seed(_read(), root)
        identifier = str(payload.get('id',''))
        if identifier not in data['servers']: raise ValueError('Connection not found')
        scope = str(payload.get('scope') or root.resolve())
        allowed = {'*',str(root.resolve()),*(r['path'] for r in project_groups()['roots'])}
        if scope not in allowed: raise ValueError('Choose this project, a saved group, or all projects')
        if payload.get('inherit'):
            data['bindings'].setdefault(scope,{}).pop(identifier,None)
        else:
            # Validate incomplete templates before enabling them.
            if payload.get('enabled'):
                server=data['servers'][identifier]
                if not (server['url'] if server['type']=='remote' else server['command']): raise ValueError('Configure this connection first')
            data['bindings'].setdefault(scope,{})[identifier] = bool(payload.get('enabled'))
        _write(data)
        return catalog(root)


def remove(root, identifier):
    with LOCK:
        data = _seed(_read(), root)
        _SESSION_KEYS.pop('mcp:'+identifier,None)
        import sys
        if sys.platform == 'darwin':
            try:
                if _keychain().get_password(SERVICE,'mcp:'+identifier):
                    _keychain().delete_password(SERVICE,'mcp:'+identifier)
            except Exception as exc: raise ValueError('Could not remove the MCP token from Keychain') from exc
        data['servers'].pop(identifier,None)
        for bindings in data['bindings'].values(): bindings.pop(identifier,None)
        _write(data)
    return catalog(root)


def save_key(root, payload):
    identifier = str(payload.get('id',''))
    if not any(s['id']==identifier for s in catalog(root)['servers']): raise ValueError('Save the connection first')
    key = str(payload.get('key','')).strip()
    if not key or len(key)>4096 or any(c in key for c in '\r\n\0'): raise ValueError('Enter a valid token')
    import sys
    if payload.get('remember',True):
        if sys.platform != 'darwin': raise ValueError('Use session storage or an environment variable on this platform')
        try: _keychain().set_password(SERVICE,'mcp:'+identifier,key)
        except Exception as exc: raise ValueError('Could not save token in macOS Keychain') from exc
    _SESSION_KEYS['mcp:'+identifier] = key
    return {'configured':True}


def runtime_servers(root, only=None):
    servers = {}
    for server in catalog(root)['servers']:
        if (only is not None and server['id'] != only) or (only is None and not server['enabled']): continue
        entry = {'type':server['type'],'enabled':True,'timeout':server['timeout']}
        if server['type']=='remote':
            if not server['url']: raise ValueError('Configure the Buildly MCP endpoint first')
            entry.update(url=server['url'],oauth=False)
            token=credential('mcp:'+server['id'],server['token_env'])
            if token: entry['headers']={'Authorization':'Bearer '+token}
        else:
            entry.update(command=server['command'],environment={name:value for name,value in {**os.environ,**runtime_environment(root)}.items() if name in server['environment']})
        servers['bbmcp_'+server['id']] = entry
    if only is None:
        from .labs import runtime_server
        servers.update(runtime_server(root))
    if only is not None and not servers: raise ValueError('Connection not found')
    return servers


def runtime_environment(root):
    # Existing Buildly settings supply the conventional variable to child servers.
    buildly = next((s for s in catalog(root)['servers'] if s['id']=='buildly'),None)
    return {'BUILDLY_MCP_URL':buildly['url']} if buildly and buildly['url'] else {}


def probe(root, identifier):
    from .opencode import find_binary, check_binary, SUPPORTED_VERSION
    binary=find_binary();check_binary(binary)
    config={'$schema':'https://opencode.ai/config.json','autoupdate':False,'share':'disabled','mcp':runtime_servers(root,identifier)}
    with tempfile.TemporaryDirectory(prefix='bb-mcp-check-') as directory:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        base=f'http://127.0.0.1:{port}';password=secrets.token_urlsafe(24)
        env={**os.environ,**runtime_environment(root),'OPENCODE_CONFIG_CONTENT':json.dumps(config),'OPENCODE_SERVER_PASSWORD':password,
             'OPENCODE_SERVER_USERNAME':'opencode','OPENCODE_DISABLE_PROJECT_CONFIG':'1','OPENCODE_DISABLE_DEFAULT_PLUGINS':'1',
             'OPENCODE_DISABLE_AUTOUPDATE':'1','OPENCODE_DISABLE_EXTERNAL_SKILLS':'1','OPENCODE_DISABLE_CLAUDE_CODE_SKILLS':'1','BB_CODE_GUARD_URL':base}
        for key in ('OPENCODE_CONFIG','OPENCODE_CONFIG_DIR','OPENCODE_DB','OPENCODE_BIN_PATH'):env.pop(key,None)
        for kind in ('CONFIG','DATA','CACHE','STATE'):env[f'XDG_{kind}_HOME']=str(Path(directory)/kind.lower())
        proc=subprocess.Popen(worker_command('bb_code.process_guard')+[binary,'serve','--hostname','127.0.0.1','--port',str(port)],
                              cwd=directory,env=env,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            deadline=time.monotonic()+45
            while time.monotonic()<deadline:
                if proc.poll() is not None:raise ValueError('Connection test runtime exited during startup')
                try:
                    response=requests.get(base+'/global/health',auth=('opencode',password),timeout=1)
                    if response.ok and response.json().get('version')==SUPPORTED_VERSION:break
                except requests.RequestException:pass
                time.sleep(.1)
            else:raise ValueError('Connection test runtime timed out')
            response=requests.get(base+'/mcp',auth=('opencode',password),timeout=75)
            response.raise_for_status()
            result=response.json().get('bbmcp_'+identifier,{'status':'failed'})
            # Do not echo remote errors that may contain headers or token values.
            status=result.get('status','failed')
            return {'status':status,'connected':status=='connected', 'output':'Connected; MCP tool discovery succeeded.' if status=='connected' else 'Could not connect. Check the endpoint, local command, credentials, and server transport. OAuth-only servers need a bearer-token connection for this version.'}
        except requests.RequestException as exc:raise ValueError('MCP connection test failed or timed out') from exc
        finally:
            proc.stdin.close()
            try:proc.wait(timeout=12)
            except subprocess.TimeoutExpired:proc.terminate();proc.wait(timeout=5)
