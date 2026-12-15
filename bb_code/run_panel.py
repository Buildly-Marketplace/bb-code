from __future__ import annotations

from contextlib import contextmanager
import fcntl
import copy
import json
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


_ALLOWED_STATUSES = {"queued", "running", "cancelling", "completed", "needs_review", "failed", "cancelled"}
_ALLOWED_PROVIDERS = {"opencode", "buster", "buildly", "local", "ollama", "openai-compatible", "unknown"}


class _RunStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._runs: dict[str, dict[str, Any]] = {}
        self._load()

    @contextmanager
    def _transaction(self):
        with self._lock:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with self.db_path.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    self._load()
                    yield
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    @contextmanager
    def _reading(self):
        """Like ``_transaction``, but never creates files: with no run history yet there is
        nothing to lock, and reading must not leave a ``.bb`` folder in the user's project."""
        if self.db_path.exists():
            with self._transaction():
                yield
        else:
            with self._lock:
                yield

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _load(self) -> None:
        if not self.db_path.exists() or not self.db_path.is_file():
            return
        try:
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        runs = data.get("runs")
        if isinstance(runs, dict):
            self._runs = runs

    def _persist(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"runs": self._runs}, indent=2, sort_keys=True) + "\n"
        tmp_path = self.db_path.with_suffix(".tmp")
        tmp_path.write_text(payload, encoding="utf-8")
        tmp_path.replace(self.db_path)

    def _coerce_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = {
            "id": str(payload.get("id") or "").strip(),
            "label": str(payload.get("label") or "").strip(),
            "description": str(payload.get("description") or "").strip(),
            "status": str(payload.get("status") or "queued").strip().lower(),
            "provider": str(payload.get("provider") or "unknown").strip().lower(),
            "started_at": str(payload.get("started_at") or "").strip(),
            "finished_at": str(payload.get("finished_at") or "").strip(),
            "summary": str(payload.get("summary") or "").strip(),
            "files_changed": [str(item) for item in payload.get("files_changed", []) or []],
            "details": payload.get("details") if isinstance(payload.get("details"), dict) else {},
            "progress": int(payload.get("progress") or 0),
            "progress_message": str(payload.get("progress_message") or "").strip(),
        }
        if run["status"] not in _ALLOWED_STATUSES:
            run["status"] = "queued"
        run["provider"] = run["provider"] if run["provider"] in _ALLOWED_PROVIDERS else "unknown"
        run["progress"] = max(0, min(100, run["progress"]))
        return run

    def _generate_run_id(self) -> str:
        for _ in range(10):
            candidate = secrets.token_urlsafe(6)
            if candidate not in self._runs and self._runs.get(candidate) is None:
                return candidate
        raise RuntimeError("Failed to generate unique run id")

    def start_run(self, label: str, provider: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
        label = (label or "").strip()
        provider = (provider or "unknown").strip().lower()
        run = self._coerce_run(
            {
                "id": self._generate_run_id(),
                "label": label,
                "provider": provider,
                "status": "queued",
                "started_at": self._now(),
                "details": details or {},
            }
        )
        with self._transaction():
            self._runs[run["id"]] = run
            self._persist()
        return copy.deepcopy(run)

    def update_run(self, run_id: str, **kwargs: Any) -> dict[str, Any]:
        run_id = (run_id or "").strip()
        with self._transaction():
            raw = self._runs.get(run_id)
            if raw is None:
                raise KeyError(run_id)
            run = self._coerce_run(raw)
            sanitized: dict[str, Any] = {}
            for key, value in kwargs.items():
                if key == "status" and isinstance(value, str):
                    value = value.strip().lower()
                    if value not in _ALLOWED_STATUSES:
                        raise ValueError(f"Unsupported run status: {value}")
                    sanitized["status"] = value
                elif key == "provider" and isinstance(value, str):
                    sanitized["provider"] = value.strip().lower()
                    if sanitized["provider"] not in _ALLOWED_PROVIDERS:
                        sanitized["provider"] = "unknown"
                elif key == "summary":
                    sanitized["summary"] = str(value).strip()
                elif key == "label":
                    sanitized["label"] = str(value).strip()
                elif key == "description":
                    sanitized["description"] = str(value).strip()
                elif key == "details" and isinstance(value, dict):
                    sanitized["details"] = value
                elif key == "files_changed" and isinstance(value, list):
                    sanitized["files_changed"] = [str(item) for item in value]
                elif key in {"started_at", "finished_at"} and isinstance(value, str):
                    sanitized[key] = value.strip()
                elif key == "progress" and isinstance(value, int):
                    sanitized["progress"] = max(0, min(100, value))
                elif key == "progress_message" and isinstance(value, str):
                    sanitized["progress_message"] = value.strip()
            run.update(sanitized)
            self._runs[run_id] = run
            self._persist()
        return copy.deepcopy(run)

    def complete_run(self, run_id: str, summary: str, files_changed: list[str] | None = None) -> dict[str, Any]:
        return self.update_run(
            run_id,
            status="completed",
            finished_at=self._now(),
            summary=summary,
            files_changed=list(files_changed or []),
            progress=100,
        )

    def fail_run(self, run_id: str, error: str) -> dict[str, Any]:
        return self.update_run(
            run_id,
            status="failed",
            finished_at=self._now(),
            summary=str(error or "").strip() or "Run failed",
            files_changed=[],
            progress=100,
        )

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        return self.update_run(run_id, status="cancelled", finished_at=self._now(), progress=100)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._reading():
            raw = self._runs.get(run_id)
            return copy.deepcopy(raw) if isinstance(raw, dict) else None

    def list_runs(self) -> list[dict[str, Any]]:
        with self._reading():
            return copy.deepcopy(list(self._runs.values()))

    def recent_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        limit = 20 if limit <= 0 else min(limit, 200)
        items = sorted(
            self.list_runs(),
            key=lambda run: str(run.get("started_at") or ""),
        )
        return [dict(run) for run in items[-limit:]]

    def clear_completed(self) -> int:
        cleared = 0
        with self._transaction():
            keep = {}
            for run_id, run in self._runs.items():
                if run.get("status") != "completed":
                    keep[run_id] = run
                else:
                    cleared += 1
            self._runs = keep
            if cleared:
                self._persist()
        return cleared


_PANELS: dict[str, _RunStore] = {}
_PANELS_LOCK = threading.RLock()


def get_run_panel(db_path: Path | str) -> _RunStore:
    key = str(Path(db_path).resolve())
    with _PANELS_LOCK:
        panel = _PANELS.get(key)
        if panel is None:
            panel = _RunStore(Path(db_path))
            _PANELS[key] = panel
        return panel


def start_run(db_path: Path, label: str, provider: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    if provider == "opencode":
        raise ValueError("Use bcode --cli -- opencode run or the Runs panel to execute OpenCode.")
    return get_run_panel(db_path).start_run(label, provider, details)


def update_run(db_path: Path, run_id: str, **kwargs: Any) -> dict[str, Any]:
    return get_run_panel(db_path).update_run(run_id, **kwargs)


def complete_run(db_path: Path, run_id: str, summary: str, files_changed: list[str] | None = None) -> dict[str, Any]:
    run = get_run_panel(db_path).get_run(run_id)
    if run and run["provider"] == "opencode":
        raise ValueError("Managed agent runs are controlled by their owning UI or foreground CLI; use Cancel there.")
    return get_run_panel(db_path).complete_run(run_id, summary, files_changed)


def fail_run(db_path: Path, run_id: str, error: str) -> dict[str, Any]:
    run = get_run_panel(db_path).get_run(run_id)
    if run and run["provider"] == "opencode":
        raise ValueError("Managed agent runs are controlled by their owning UI or foreground CLI; use Cancel there.")
    return get_run_panel(db_path).fail_run(run_id, error)


def cancel_run(db_path: Path, run_id: str) -> dict[str, Any]:
    run = get_run_panel(db_path).get_run(run_id)
    if run and run["provider"] == "opencode":
        raise ValueError("Managed agent runs are controlled by their owning UI or foreground CLI; use Cancel there.")
    return get_run_panel(db_path).cancel_run(run_id)


def get_run(db_path: Path, run_id: str) -> dict[str, Any] | None:
    return get_run_panel(db_path).get_run(run_id)


def list_runs(db_path: Path) -> list[dict[str, Any]]:
    return get_run_panel(db_path).list_runs()


def recent_runs(db_path: Path, limit: int = 20) -> list[dict[str, Any]]:
    return get_run_panel(db_path).recent_runs(limit)


def clear_completed(db_path: Path) -> int:
    return get_run_panel(db_path).clear_completed()
