"""Run with a clean wheel environment, outside the source checkout."""
from pathlib import Path
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from bb_code.web_ui import WorkspaceSession, _make_handler

with tempfile.TemporaryDirectory(prefix='bb-package-') as directory:
    server = ThreadingHTTPServer(('127.0.0.1', 0), _make_handler(WorkspaceSession(Path(directory))))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path, content_type in [('/', 'text/html'), ('/manifest.json', 'json'),
                                   ('/service-worker.js', 'javascript'), ('/icon.png', 'image/png')]:
            with urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}{path}', timeout=5) as response:
                assert content_type in response.headers['Content-Type'], (path, response.headers)
                assert response.read(), path
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
print('PASS: installed package serves UI, manifest, service worker, and icon')
