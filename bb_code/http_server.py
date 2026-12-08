"""Workspace HTTP server sized for the bundled editor's parallel asset requests."""
from http.server import ThreadingHTTPServer


class WorkspaceHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128
