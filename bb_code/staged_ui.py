"""Desktop control of reviewed, explicitly enabled Python test runs."""

import hashlib
import json
import shlex
import threading
import time
from pathlib import Path

from .focused import progress
from .staged import execute


class StagedPanel:
    def __init__(self, directory=None):
        self.directory = directory or Path.home() / ".bb-code" / "checkpoints"
        self.lock = threading.RLock()
        self.active = None
        self.stop = threading.Event()

    def path(self, root):
        return self.directory / (
            hashlib.sha256(str(root.resolve()).encode()).hexdigest() + ".json"
        )

    def status(self, root):
        with self.lock:
            path = self.path(root)
            if not path.exists():
                return {}
            data = json.loads(path.read_text())
            data["active"] = root == self.active
            if not data["active"] and data["status"] == "running":
                data["status"] = "interrupted"
            data["elapsed"] = (
                int(time.time() - data["started"])
                if data["active"]
                else data.get("elapsed", 0)
            )
            return data

    def handle(self, root, payload, settings):
        with self.lock:
            op = payload.get("action")
            prior = self.status(root)
            if op == "status":
                return prior
            if (
                op in {"start", "resume"}
                and self.active is None
                and prior.get("candidate")
                and op == "resume"
            ) and not (Path(prior["candidate"]).parent / "run.json").is_file():
                raise ValueError("Checkpoint no longer available.")
            if op == "pause" and root == self.active:
                self.stop.set()
                return prior
            if self.active or op not in ("start", "resume"):
                raise ValueError("Finish the active run first.")
            if payload.get("trusted") is not True:
                raise ValueError("Confirm trusted test execution.")
            scope = "modern" if (root / "modern/manage.py").is_file() else "."
            python = root / scope / ".venv/bin/python"
            if not python.is_file():
                raise ValueError(
                    "Requires .venv/bin/python with pytest in the project or modern app."
                )
            task = (
                prior.get("task", "")
                if op == "resume"
                else str(payload.get("task", ""))
            ).strip()
            resume = prior.get("candidate") if op == "resume" else None
            if not task or len(task) > 16000 or (op == "resume" and not resume):
                raise ValueError("Missing task or checkpoint.")
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            state = {
                "task": task,
                "started": time.time(),
                "status": "running",
                "candidate": resume,
                "events": [],
                "model": settings.model,
            }
            path = self.path(root)

            def save():
                with self.lock:
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(state))
                    tmp.replace(path)

            def update(message):
                if message.startswith("Candidate "):
                    state["working"] = message[10:].rsplit(" at ", 1)[0]
                if (
                    "working" in state
                    and (Path(state["working"]).parent / "run.json").is_file()
                ):
                    state["candidate"] = state["working"]
                if message.startswith("Step "):
                    state["step"] = message
                state["events"] = (state["events"] + [message])[-10:]
                save()
                if self.stop.is_set():
                    raise RuntimeError("Paused at last passing checkpoint")

            def worker():
                progress.set(update)
                try:
                    execute(
                        root,
                        scope,
                        task,
                        shlex.join([str(python), "-m", "pytest", "-q"]),
                        settings,
                        resume=resume,
                        notify=update,
                        fallback=(settings.split_model_overrides or {}).get("code", ""),
                    )
                    state["status"] = "review"
                except Exception as exc:  # noqa: BLE001 - surface worker failures to the desktop
                    state["status"] = "paused" if self.stop.is_set() else "failed"
                    state["events"].append(str(exc)[-400:])
                finally:
                    with self.lock:
                        self.active = None
                        state["elapsed"] = int(time.time() - state["started"])
                        save()

            save()
            self.active = root
            self.stop.clear()
            threading.Thread(target=worker, daemon=True).start()
            return self.status(root)
