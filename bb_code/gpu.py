"""Cooperative Ollama scheduling across bcode processes using a common lock directory."""

from __future__ import annotations

import errno
import hashlib
import os
import time
from contextlib import contextmanager
from urllib.parse import urlsplit
from pathlib import Path

import requests

from .providers import data_directory


def endpoint(url):
    parsed = urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return f"{parsed.hostname}:{port}"


def foreign_model(url, model):
    try:
        reply = requests.get(url.rstrip("/") + "/api/ps", timeout=2)
        reply.raise_for_status()
        names = [item.get("name") for item in reply.json()["models"]]
        return bool(names) and model not in names and model + ":latest" not in names
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        return False


def _try_lock(file):
    if os.name == "nt":
        import msvcrt

        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def lease(url, model, *, notify=print, cancel=lambda: None, grace=0, timeout=900):
    """Hold one advisory lock per endpoint. Closing a handle releases it on exit."""
    digest = hashlib.sha256(endpoint(url).encode()).hexdigest()
    deadline = time.monotonic() + timeout
    waiting = False
    shared = os.getenv("BB_CODE_GPU_QUEUE_DIR")
    directory = Path(shared).expanduser() if shared else data_directory()
    if shared and (not directory.is_absolute() or not directory.is_dir()):
        raise ValueError("BB_CODE_GPU_QUEUE_DIR must be an existing absolute directory")
    with (directory / f"gpu-{digest}.lock").open("a+b") as file:
        while True:
            cancel()
            try:
                _try_lock(file)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
            if not waiting:
                notify("Waiting for another bcode job to release Ollama")
                waiting = True
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out in the local Ollama queue")
            time.sleep(0.2)
        # Ollama reports residency, not activity. Give another model a short
        # grace period without waiting for its entire keep-alive interval.
        until = time.monotonic() + min(30, grace)
        if grace > 0 and foreign_model(url, model):
            notify("Another model is resident. Deferring the model switch briefly.")
            while time.monotonic() < until:
                cancel()
                time.sleep(0.2)
        cancel()
        yield
