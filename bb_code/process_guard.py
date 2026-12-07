"""Private subprocess supervisor. EOF on stdin means its bb-code owner is gone.

Launch this file with a command argv; the child gets no stdin/control descriptor.
No dependency on a checkout or the user's Python module search path.
"""
from __future__ import annotations

import base64
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request


def abort_sessions() -> None:
    base = os.environ.get("BB_CODE_GUARD_URL")
    if not base:
        return
    token = base64.b64encode(("opencode:" + os.environ["OPENCODE_SERVER_PASSWORD"]).encode()).decode()
    headers = {"Authorization": "Basic " + token}
    try:
        with urllib.request.urlopen(urllib.request.Request(base + "/session/status", headers=headers), timeout=.5) as response:
            sessions = json.load(response)
        # This server belongs to exactly one run. Bound cleanup even if a peer misbehaves.
        for session in list(sessions)[:2]:
            request = urllib.request.Request(base + "/session/" + session + "/abort", headers=headers, method="POST")
            with urllib.request.urlopen(request, timeout=.5):
                pass
    except Exception:
        pass


def main() -> int:
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: stop.set())

    def watch_owner() -> None:
        try:
            os.read(sys.stdin.fileno(), 1)
        finally:
            stop.set()

    threading.Thread(target=watch_owner, daemon=True).start()
    child = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, start_new_session=True)
    code = None
    try:
        while not stop.wait(.05):
            code = child.poll()
            if code is not None:
                break
    finally:
        if stop.is_set():
            abort_sessions()
        # Also clear background descendants when the main command exits normally.
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait(timeout=2)
    return code if code is not None else 130


if __name__ == "__main__":
    sys.exit(main())
