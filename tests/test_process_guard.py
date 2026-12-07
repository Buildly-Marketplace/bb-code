import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from bb_code import process_guard


def test_supervisor_stops_child_when_owner_is_killed(tmp_path):
    pidfile = tmp_path / "child.pid"
    child_code = "import os,time;open(" + repr(str(pidfile)) + ",'w').write(str(os.getpid()));time.sleep(60)"
    parent_code = "import subprocess,sys,time;subprocess.Popen(" + repr([
        sys.executable, process_guard.__file__, sys.executable, "-c", child_code
    ]) + ",stdin=subprocess.PIPE);time.sleep(60)"
    parent = subprocess.Popen([sys.executable, "-c", parent_code])
    child_pid = None
    try:
        deadline = time.monotonic() + 5
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(.05)
        assert pidfile.exists()
        child_pid = int(pidfile.read_text())
        parent.kill()
        parent.wait(timeout=2)
        deadline = time.monotonic() + 5
        alive = True
        while time.monotonic() < deadline:
            try: os.kill(child_pid, 0)
            except ProcessLookupError:
                alive = False
                break
            time.sleep(.05)
        assert not alive, "Supervisor left the execution child running after owner death"
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait()
        if child_pid:
            try: os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError: pass


def test_supervisor_exits_cleanly_while_owner_pipe_stays_open():
    # Model preparation finishes before the parent closes its liveness pipe.
    proc = subprocess.Popen([sys.executable, process_guard.__file__, sys.executable,
                             '-c', 'print("prepared")'], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert proc.wait(timeout=5) == 0
        assert proc.stdout.read() == b'prepared\n'
        assert proc.stderr.read() == b''
    finally:
        proc.stdin.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
