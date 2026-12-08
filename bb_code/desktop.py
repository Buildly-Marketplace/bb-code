"""Authenticated, owner-bound backend for the native desktop shell."""
from __future__ import annotations

import argparse
from http.cookies import SimpleCookie
from bb_code.http_server import WorkspaceHTTPServer as ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import sys
import threading

from .opencode_runner import close_runner
from .web_ui import WorkspaceSession, _make_handler


def desktop_handler(session: WorkspaceSession):
    base = _make_handler(session)

    class Handler(base):
        def authenticated(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get('Cookie', ''))
                value = cookie.get('bb_desktop')
                valid = value and secrets.compare_digest(value.value, session.token)
            except Exception:
                valid = False
            if not valid:
                self.send_error(403)
            return bool(valid)

        def do_GET(self):
            if self.authenticated():
                super().do_GET()

        def do_POST(self):
            if self.authenticated():
                super().do_POST()

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--workspace', required=True, type=Path)
    args = parser.parse_args()
    session = WorkspaceSession(args.workspace.resolve())
    server = ThreadingHTTPServer(('127.0.0.1', 0), desktop_handler(session))

    def owner_watch():
        try:
            os.read(sys.stdin.fileno(), 1)
        finally:
            server.shutdown()

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threading.Thread(target=owner_watch, daemon=True).start()
    print(json.dumps({'url': f'http://127.0.0.1:{server.server_port}',
                      'token': session.token, 'pid': os.getpid()}), flush=True)
    try:
        server.serve_forever(poll_interval=.1)
    except KeyboardInterrupt:
        pass
    finally:
        close_runner(session.settings_root)
        server.server_close()


if __name__ == '__main__':
    main()
