import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer

import requests

from bb_code.desktop import desktop_handler
from bb_code.web_ui import WorkspaceSession
from bb_code.subprocess_entry import worker_command


def test_desktop_requires_cookie_for_html_assets_and_api(tmp_path):
    session = WorkspaceSession(tmp_path)
    server = ThreadingHTTPServer(('127.0.0.1', 0), desktop_handler(session))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        for route in ['/', '/api/workspace', '/icon.png']:
            assert requests.get(base + route).status_code == 403
            assert requests.get(base + route, cookies={'bb_desktop': 'wrong'}).status_code == 403
            assert requests.get(base + route, cookies={'bb_desktop': session.token}).status_code == 200
        assert requests.post(base + '/api/chat', json={}).status_code == 403
        # Desktop cookie does not replace the existing CSRF protection.
        assert requests.post(base + '/api/chat', json={}, cookies={'bb_desktop': session.token}).status_code == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_desktop_uses_ephemeral_loopback_port_and_exits_with_owner(tmp_path):
    proc = subprocess.Popen([sys.executable, '-m', 'bb_code.desktop', '--workspace', str(tmp_path)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        ready = json.loads(proc.stdout.readline())
        assert ready['url'].startswith('http://127.0.0.1:')
        assert ready['pid'] == proc.pid
        response = requests.get(ready['url'] + '/api/workspace', cookies={'bb_desktop': ready['token']})
        assert response.json()['root'] == str(tmp_path.resolve())
        proc.stdin.close()
        assert proc.wait(timeout=5) == 0, proc.stderr.read()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_worker_entry_uses_frozen_executable(monkeypatch):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert worker_command('bb_code.model_prepare') == [sys.executable, '--bb-internal', 'bb_code.model_prepare']


def test_project_python_does_not_reenter_frozen_backend(tmp_path, monkeypatch):
    from bb_code.subprocess_entry import project_python
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    python = tmp_path / '.venv/bin/python'
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\n')
    python.chmod(0o755)
    assert project_python(tmp_path) == str(python)


def test_missing_project_python_has_actionable_error(tmp_path, monkeypatch):
    import pytest
    from bb_code.subprocess_entry import project_python
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr('shutil.which', lambda name: None)
    with pytest.raises(FileNotFoundError, match='project Python dependencies'):
        project_python(tmp_path)
