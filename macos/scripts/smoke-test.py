"""Exercise an extracted app's backend with only bundled/system tools.

python3 macos/scripts/smoke-test.py '/path/Buildly Code.app' --ollama http://alderaan.home:11434
The optional live test sends only a disposable two-line fixture to the model.
"""
import argparse
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument('app', type=Path)
parser.add_argument('--ollama')
parser.add_argument('--unborn', action='store_true', help='Exercise the agent before the first commit')
parser.add_argument('--native', action='store_true', help='Launch the actual SwiftUI app through LaunchServices')
parser.add_argument('--report-dir', type=Path)
parser.add_argument('--model', default='qwen2.5-coder:14b')
args = parser.parse_args()
resources = args.app.resolve() / 'Contents/Resources'
backend = resources / 'backend/buildly-code-backend'
git = resources / 'tools/git'
with tempfile.TemporaryDirectory(prefix='bb-code-mac-smoke-') as temp:
    root = Path(temp).resolve() / 'Fixture with spaces'
    root.mkdir()
    env = {**os.environ, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_TEMPLATE_DIR': str(resources / 'git-templates')}
    for key in ('PYTHONPATH', 'PYTHONHOME', 'BB_CODE_OPENCODE_BIN', 'OPENCODE_BIN_PATH'):
        env.pop(key, None)
    def git_run(*cmd):
        return subprocess.run([str(git), '-C', str(root), *cmd], env=env, check=True, capture_output=True)
    git_run('init', '-q')
    git_run('config', 'user.name', 'bb-code packaging test')
    git_run('config', 'user.email', 'test@localhost')
    (root / '.gitignore').write_text('.bb/\n__pycache__/\n')
    original = 'def add(a, b):\n    return a - b\n'
    (root / 'calculator.py').write_text(original)
    (root / 'test_calculator.py').write_text(
        'import unittest\nfrom calculator import add\nclass Tests(unittest.TestCase):\n'
        '    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n')
    if not args.unborn:
        git_run('add', '.')
        git_run('commit', '-qm', 'fixture')
    if args.ollama:
        (root / '.bb').mkdir()
        (root / '.bb/settings.json').write_text(json.dumps({'provider': 'ollama', 'ollama_url': args.ollama, 'model': args.model}))
    connection_file = Path(temp) / 'connection.json'
    ui_report = Path(temp) / 'ui-result.json'
    proc = None
    ready = None
    native_closed = False
    if args.native:
        subprocess.run(['open', '-n', str(args.app.resolve()), '--args', '--workspace', str(root),
                        '--connection-file', str(connection_file), '--ui-smoke-output', str(ui_report)], check=True)
    else:
        proc = subprocess.Popen([str(backend), '--desktop', '--workspace', str(root)], env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        if args.native:
            for _ in range(300):
                if connection_file.exists(): break
                time.sleep(.1)
            ready = json.loads(connection_file.read_text())
        else:
            assert select.select([proc.stdout], [], [], 30)[0], 'No backend readiness handshake'
            line = proc.stdout.readline()
            assert line, proc.stderr.read().decode()
            ready = json.loads(line)
        def api(path, payload=None, authenticated=True):
            headers = {'Content-Type': 'application/json'}
            if authenticated:
                headers.update({'Cookie': 'bb_desktop=' + ready['token'], 'X-BB-Code-Token': ready['token']})
            request = urllib.request.Request(ready['url'] + path, headers=headers,
                data=None if payload is None else json.dumps(payload).encode())
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
                return json.loads(data) if 'json' in response.headers['Content-Type'] else data
        try:
            api('/', authenticated=False)
            raise AssertionError('Unauthenticated desktop request succeeded')
        except urllib.error.HTTPError as error:
            assert error.code == 403
        for path in ['/', '/icon.png', '/manifest.json', '/service-worker.js', '/static/ide.js', '/static/providers.js', '/static/projects.js', '/static/mcp.js', '/static/labs.js', '/static/vendor/monaco/vs/editor/editor.main.js']:
            assert api(path), path
        assert api('/api/workspace')['root'] == str(root)
        status = subprocess.run([str(backend), 'opencode', 'status'], env=env, capture_output=True, text=True, check=True)
        assert json.loads(status.stdout)['opencode']['ready']
        print('PASS: relocated frozen backend, bundled Git/runtime, authenticated UI/assets', flush=True)
        if args.ollama:
            command = 'python3 -m unittest -v'
            task = ("First run python3 -m unittest -v to observe the failing test. Then fix the addition bug in calculator.py. "
                    "Use the read tool with filePath calculator.py to inspect the file; do not use a shell read command. Use the edit tool to edit only calculator.py, then run python3 -m unittest -v and report the actual result. Do not commit.")
            run = api('/api/chat', {'mode': 'agent', 'message': task})['run']
            seen = set()
            deadline = time.monotonic() + 420
            while time.monotonic() < deadline:
                result = api('/run-panel/runs/' + run['id'])
                for permission in result['details'].get('permissions', []):
                    if permission['id'] in seen:
                        continue
                    allowed = ((permission.get('permission') == 'edit' and permission.get('patterns') == ['calculator.py']) or
                               (permission.get('permission') == 'bash' and permission.get('patterns') == [command]))
                    api('/run-panel/runs/' + run['id'] + '/permission', {'request_id': permission['id'], 'reply': 'once' if allowed else 'reject'})
                    seen.add(permission['id'])
                    print('Approved' if allowed else 'Rejected', permission.get('permission'), flush=True)
                if result['status'] in ('completed', 'needs_review', 'failed', 'cancelled'):
                    break
                time.sleep(.5)
            if result['status'] != 'completed':
                for log in (root / '.bb/agent-runs' / run['id']).glob('*.log'):
                    print(log.name + ': ' + log.read_text(errors='replace')[-3000:], flush=True)
            assert result['status'] == 'completed', result
            assert result['details']['recovered_tool_errors'] >= 1, result
            assert result['files_changed'] == ['calculator.py']
            if args.unborn:
                assert not git_run('branch', '--list').stdout
                assert not git_run('ls-files').stdout
            assert (Path(result['details']['worktree']) / 'calculator.py').read_text() == 'def add(a, b):\n    return a + b\n'
            assert (root / 'calculator.py').read_text() == original
            print('PASS: Alderaan failed check → approved edit → passing check, recovered classification, source unchanged', flush=True)
            activity = api('/run-panel/runs/' + run['id'] + '/activity')
            assert any(c['path'] == 'calculator.py' for c in activity['changes']), activity
            diff = api('/run-panel/runs/' + run['id'] + '/file?path=calculator.py')
            assert diff['before'] == original and 'return a + b' in diff['after'], diff
            ledger = api('/api/usage?scope=workspace')
            assert any(r['run_id'] == run['id'] and r['provider'] == 'ollama' for r in ledger['recent']), ledger
            print('PASS: agent activity, before/after file review, and local usage ledger', flush=True)
            # Start a second real run and cancel it during setup; no approvals issued.
            second = api('/api/chat', {'mode': 'agent', 'message': 'Read calculator.py and describe it.'})['run']
            start = time.monotonic()
            cancelled = api('/run-panel/runs/' + second['id'] + '/cancel', {})
            assert time.monotonic() - start < 2
            for _ in range(100):
                cancelled = api('/run-panel/runs/' + second['id'])
                if cancelled['status'] == 'cancelled': break
                time.sleep(.1)
            assert cancelled['status'] == 'cancelled', cancelled
            print('PASS: bundled runtime cancellation during setup', flush=True)
        if args.native:
            for _ in range(300):
                if ui_report.exists(): break
                time.sleep(.1)
            ui = json.loads(ui_report.read_text())
            assert ui['passed'], ui
            assert ui['endpoint'] == args.ollama, ui
            assert ui['model'] == args.model, ui
            if args.report_dir:
                import shutil
                args.report_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ui_report, args.report_dir / 'native-ui.json')
                shutil.copy2(ui_report.with_suffix('.png'), args.report_dir / 'native-ui.png')
            print('PASS: actual native WebKit composer, Settings, and Alderaan model discovery', flush=True)
            # Let the native run-status poll observe the just-cancelled run.
            time.sleep(3)
            # The bcode launcher must deliver folder events to an already-running app.
            second_root = Path(temp).resolve() / 'Second project with spaces'
            second_root.mkdir()
            previous_pid = ready['pid']
            subprocess.run([str(backend), '--bcode', str(second_root), '--app'], env=env, check=True)
            for _ in range(300):
                try:
                    changed = json.loads(connection_file.read_text())
                    if changed['pid'] != previous_pid:
                        ready = changed
                        break
                except (OSError, ValueError):
                    pass
                time.sleep(.1)
            assert ready['pid'] != previous_pid, 'bcode did not open the requested project in the running app'
            assert api('/api/workspace')['root'] == str(second_root)
            try:
                os.kill(previous_pid, 0)
                raise AssertionError('Switching projects left the previous backend alive')
            except ProcessLookupError:
                pass
            print('PASS: bcode opens a folder in the running native app and cleans up the previous backend', flush=True)
            subprocess.run(['osascript', '-e', 'tell application id "com.buildly.code" to quit'], check=True)
            native_closed = True
            alive = True
            for _ in range(150):
                try: os.kill(ready['pid'], 0)
                except ProcessLookupError:
                    alive = False
                    break
                time.sleep(.1)
            assert not alive, 'Native app quit left its backend running'
        else:
            proc.stdin.close()
            assert proc.wait(timeout=15) == 0, proc.stderr.read().decode()
        print('PASS: backend exits cleanly when desktop owner disconnects', flush=True)
    finally:
        if args.native and not native_closed:
            subprocess.run(['osascript', '-e', 'tell application id "com.buildly.code" to quit'], capture_output=True)
        elif proc is not None and proc.poll() is None:
            proc.stdin.close()
            try: proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
