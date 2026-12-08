"""Managed OpenCode 1.2.27 sessions, isolated Git snapshots, and run lifecycle."""
from __future__ import annotations

import atexit
import hashlib
import fcntl
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import sys
import subprocess
import threading
import time
from typing import Any

import requests

from .agent_results import classify_tools
from .subprocess_entry import worker_command
from .providers import PROVIDERS, credential
from . import usage, mcp_connections
from .opencode import check_binary, find_binary, SUPPORTED_VERSION
from .run_panel import get_run_panel
from .settings import AgentSettings

TERMINAL = {"completed", "needs_review", "failed", "cancelled"}


class RunCancelled(Exception):
    pass
PERMISSIONS = {"*": "ask", "read": "allow", "glob": "allow", "grep": "allow",
               "list": "allow", "todowrite": "allow", "todoread": "allow",
               "task": "deny", "question": "deny", "external_directory": "ask"}


_GIT_STATE = threading.local()


def git(root: Path, *args: str, env: dict[str, str] | None = None, input: bytes | None = None) -> bytes:
    proc = subprocess.Popen(["git", "-C", str(root), *args], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, start_new_session=True)
    deadline = time.monotonic() + 60
    stop = getattr(_GIT_STATE, "stop", None)
    try:
        while True:
            if stop is not None and stop.is_set():
                raise RunCancelled()
            if time.monotonic() >= deadline:
                raise ValueError("Git command timed out.")
            try:
                out, error = proc.communicate(input=input, timeout=.1)
                break
            except subprocess.TimeoutExpired:
                input = None
        if proc.returncode:
            raise ValueError(error.decode(errors="replace")[:1000] or "Git command failed")
        return out
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()


def stage_snapshot(root: Path, env: dict[str, str]) -> None:
    names = git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z", env=env)
    paths = sorted({p for p in names.split(b"\0") if p and p != b".bb" and not p.startswith(b".bb/")})
    if paths:
        git(root, "--literal-pathspecs", "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul",
            input=b"\0".join(paths) + b"\0", env=env)


def snapshot(root: Path, destination: Path) -> str:
    """Use a temporary index: preserve staged/unstaged changes and nonignored files."""
    top = Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel")).strip()).resolve()
    if top != root.resolve():
        raise ValueError("Select the Git repository root before starting an agent run.")
    parent = git(root, "rev-parse", "HEAD").decode().strip()
    destination.parent.mkdir(parents=True, exist_ok=True)
    index = destination.parent / "snapshot-index"
    env = {**os.environ, "GIT_INDEX_FILE": str(index),
           "GIT_AUTHOR_NAME": "Buildly Code", "GIT_AUTHOR_EMAIL": "bb-code@localhost",
           "GIT_COMMITTER_NAME": "Buildly Code", "GIT_COMMITTER_EMAIL": "bb-code@localhost"}
    try:
        git(root, "read-tree", "HEAD", env=env)
        stage_snapshot(root, env)
        tree = git(root, "write-tree", env=env).decode().strip()
        commit = git(root, "commit-tree", tree, "-p", parent, env=env,
                     input=b"bb-code agent input snapshot\n").decode().strip()
        git(root, "worktree", "add", "--detach", str(destination), commit)
        return commit
    finally:
        index.unlink(missing_ok=True)


def collect_diff(worktree: Path, baseline: str) -> tuple[list[str], str]:
    index = worktree.parent / "diff-index"
    env = {**os.environ, "GIT_INDEX_FILE": str(index)}
    try:
        git(worktree, "read-tree", baseline, env=env)
        stage_snapshot(worktree, env)
        names = git(worktree, "diff", "--cached", "--name-only", "-z", baseline, env=env)
        patch = git(worktree, "diff", "--cached", "--binary", baseline, env=env)
        path = worktree.parent / "changes.patch"
        path.write_bytes(patch)
        return [os.fsdecode(n) for n in names.split(b"\0") if n], patch.decode(errors="replace")[:200_000]
    finally:
        index.unlink(missing_ok=True)


def runtime_config(settings: AgentSettings, root: Path | None = None) -> dict[str, Any]:
    if settings.provider == "ollama":
        base = settings.ollama_url.rstrip("/") + "/v1"
        key = "local"
    elif settings.provider in {"openai", "anthropic", "xai"}:
        base = PROVIDERS[settings.provider]['base_url']
        key = credential(settings.provider)
        if not key:
            raise ValueError('Add an API key in Providers before starting a cloud agent.')
    elif settings.provider == "openai-compatible":
        base = settings.api_base_url.rstrip("/")
        key = credential(settings.provider, settings.api_key_env_var)
        if not key:
            raise ValueError(f"Set {settings.api_key_env_var} before starting the agent.")
    else:
        raise ValueError("Agent execution supports Ollama or OpenAI-compatible providers.")
    if not base.startswith(("http://", "https://")):
        raise ValueError("Configure a valid model endpoint in Settings.")
    return {
        "$schema": "https://opencode.ai/config.json", "autoupdate": False,
        "share": "disabled", "enabled_providers": ["bb-code"],
        "mcp": mcp_connections.runtime_servers(root) if root is not None else {},
        "model": f"bb-code/{settings.model}", "small_model": f"bb-code/{settings.model}",
        "provider": {"bb-code": {"npm": "@ai-sdk/anthropic" if settings.provider == "anthropic" else "@ai-sdk/openai-compatible", "name": "Buildly Code model",
            "options": {"baseURL": base, "apiKey": key},
            "models": {settings.model: {"name": settings.model, "tool_call": True,
                "limit": {"context": 16384, "output": 4096}}}}},
        "agent": {"bb-code": {"mode": "primary", "description": "Approval-gated Buildly Code agent",
            "prompt": "Complete the user's coding task. Inspect files, make focused edits, and run relevant tests. Report actual test results and limitations. Do not commit or push. Ask permission before edits or commands.",
            "permission": PERMISSIONS}},
        "permission": PERMISSIONS,
    }


def prepare_model(settings: AgentSettings, config: dict[str, Any]) -> dict[str, Any]:
    """Ollama's OpenAI endpoint otherwise silently uses its 4K default context.

    Create a named profile sharing the existing weights, without changing the
    source model or server-wide options. The profile is reusable across runs.
    """
    if settings.provider != "ollama":
        return config
    base = settings.ollama_url.rstrip("/")
    response = requests.post(base + "/api/show", json={"model": settings.model}, timeout=15)
    response.raise_for_status()
    if "tools" not in response.json().get("capabilities", []):
        raise ValueError(f"Model {settings.model} does not advertise tool support. Select a tool-capable model in Settings.")
    alias = "bb-code-agent-" + hashlib.sha256(settings.model.encode()).hexdigest()[:12] + ":16k"
    response = requests.post(base + "/api/create", json={"model": alias, "from": settings.model,
        "stream": False, "parameters": {"num_ctx": 16384, "temperature": 0.2}}, timeout=120)
    response.raise_for_status()
    data = response.json()
    if data.get("error") or data.get("status") != "success":
        raise ValueError("Could not prepare the Ollama agent context profile: " + str(data.get("error", data)))
    config = json.loads(json.dumps(config))
    model_config = config["provider"]["bb-code"]["models"].pop(settings.model)
    config["provider"]["bb-code"]["models"][alias] = model_config
    config["model"] = config["small_model"] = "bb-code/" + alias
    return config


class OpenCodeRunner:
    def __init__(self, status_path: Path) -> None:
        status_path.parent.mkdir(parents=True, exist_ok=True)
        self._lease = status_path.with_suffix(".owner.lock").open("a")
        try:
            fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._lease.close()
            raise ValueError("Another Buildly Code process manages this workspace's agent runs. Use its Runs panel or stop it first.") from exc
        self.store = get_run_panel(status_path)
        self.directory = status_path.parent / "agent-runs"
        self.lock = threading.RLock()
        self.active: dict[str, dict[str, Any]] = {}
        self._closed = False
        # A crashed private server cannot be reattached with a lost ephemeral password.
        for run in self.store.list_runs():
            if run["provider"] == "opencode" and run["status"] not in TERMINAL:
                self.store.fail_run(run["id"], "Buildly Code restarted before this run finalized. Its private supervisor stops the runtime when the owner disconnects; inspect retained partial changes before retrying.")
        atexit.register(self.close)

    def start(self, root: Path, task: str, settings: AgentSettings) -> dict[str, Any]:
        task = task.strip()
        if not task or len(task) > 32000:
            raise ValueError("Enter an agent task between 1 and 32000 characters.")
        config = runtime_config(settings, root)
        binary = find_binary()
        check_binary(binary)
        # Validate before creating a persisted run, then reserve one GPU task at a time.
        git(root, "rev-parse", "--verify", "HEAD")
        with self.lock:
            if self._closed:
                raise ValueError("This runner is closed.")
            if self.active:
                raise ValueError("An agent run is already active in this workspace. Cancel it or wait for completion.")
            run = self.store.start_run(task[:120], "opencode", {"task": task, "repository": str(root),
                "model": settings.model, "model_provider": settings.provider, "runtime_version": SUPPORTED_VERSION})
            control = {"stop": threading.Event(), "proc": None, "session": None,
                       "thread": None, "api_lock": threading.Lock(), "process_lock": threading.Lock()}
            self.active[run["id"]] = control
            thread = threading.Thread(target=self._execute, args=(run["id"], root, task, config, binary, control, settings), daemon=True)
            control["thread"] = thread
            thread.start()
            return run

    def _details(self, run_id: str, **values: Any) -> None:
        with self.lock:
            run = self.store.get_run(run_id)
            details = {**run["details"], **values}
            self.store.update_run(run_id, details=details)

    def _request(self, control: dict, method: str, path: str, **kwargs: Any) -> Any:
        # Each call has its own transport; concurrent approval/abort never shares Session state.
        response = requests.request(method, control["url"] + path, auth=("opencode", control["password"]),
                                    timeout=kwargs.pop("timeout", 10), **kwargs)
        if not response.ok:
            raise RuntimeError(f"OpenCode {path} returned HTTP {response.status_code}: {response.text[:500]}")
        return response.json() if response.content else None

    def _execute(self, run_id: str, root: Path, task: str, config: dict, binary: str, control: dict, settings: AgentSettings) -> None:
        worktree = self.directory / run_id / "worktree"
        baseline = None
        result_status, result_text = "failed", "Agent did not finish."
        try:
            self.store.update_run(run_id, status="running", progress_message="Preparing model context")
            config = self._prepare_model(settings, config, worktree.parent, control)
            self._details(run_id, effective_model=config["model"], context_tokens=16384)
            if control["stop"].is_set():
                return
            self.store.update_run(run_id, progress_message="Preparing isolated worktree")
            _GIT_STATE.stop = control["stop"]
            try:
                baseline = snapshot(root, worktree)
            finally:
                _GIT_STATE.stop = None
            self._details(run_id, worktree=str(worktree), baseline=baseline)
            if control["stop"].is_set():
                return
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            control["url"] = f"http://127.0.0.1:{port}"
            control["password"] = secrets.token_urlsafe(32)
            state = worktree.parent / "runtime"
            env = {**os.environ, **mcp_connections.runtime_environment(root), "OPENCODE_SERVER_PASSWORD": control["password"],
                   "OPENCODE_SERVER_USERNAME": "opencode", "OPENCODE_CONFIG_CONTENT": json.dumps(config),
                   "PYTHONDONTWRITEBYTECODE": "1", "OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_DEFAULT_PLUGINS": "1",
                   "OPENCODE_DISABLE_EXTERNAL_SKILLS": "1", "OPENCODE_DISABLE_CLAUDE_CODE_SKILLS": "1"}
            for kind in ("CONFIG", "DATA", "CACHE", "STATE"):
                env[f"XDG_{kind}_HOME"] = str(state / kind.lower())
            # Do not inherit a user-selected config/database from another OpenCode version.
            for key in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_DB", "OPENCODE_BIN_PATH"):
                env.pop(key, None)
            env["BB_CODE_GUARD_URL"] = control["url"]
            with open(worktree.parent / "server.log", "wb") as log:
                self._spawn(control, [binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)],
                            cwd=worktree, env=env, stdout=log, stderr=log)
            ready = False
            for _ in range(240):
                if control["stop"].wait(.25):
                    return
                if control["proc"].poll() is not None:
                    raise RuntimeError("OpenCode exited during startup. Inspect server.log in the run directory.")
                try:
                    ready = self._request(control, "GET", "/global/health", timeout=1).get("version") == SUPPORTED_VERSION
                except (requests.RequestException, RuntimeError):
                    continue
                if ready:
                    break
            if not ready:
                raise RuntimeError("OpenCode startup timed out.")
            if config.get("mcp"):
                connections = self._request(control, "GET", "/mcp", timeout=75)
                statuses = {name: value.get("status", "failed") for name, value in connections.items() if name in config["mcp"]}
                self._details(run_id, mcp_connections=statuses)
                if any(statuses.get(name) != "connected" for name in config["mcp"]):
                    raise ValueError("An enabled MCP connection failed. Test or disable it in MCP Connections before retrying.")
            # Session-scoped rules override inherited project agent permissions.
            rules = [{"permission": action, "pattern": "*", "action": effect} for action, effect in PERMISSIONS.items()]
            session = self._request(control, "POST", "/session", json={"title": task[:120], "permission": rules})
            control["session"] = session["id"]
            self._details(run_id, session_id=session["id"])
            with control["api_lock"]:
                if control["stop"].is_set():
                    return
                self._request(control, "POST", f"/session/{session['id']}/prompt_async", json={
                    "agent": "bb-code", "model": {"providerID": "bb-code", "modelID": config["model"].split("/", 1)[1]},
                    "parts": [{"type": "text", "text": task}]})
            self.store.update_run(run_id, progress_message="Agent running")
            deadline = time.monotonic() + int(os.getenv("BB_CODE_AGENT_TIMEOUT", "1800"))
            empty_idle = 0
            while not control["stop"].wait(.5):
                if time.monotonic() > deadline:
                    raise RuntimeError("Agent run timed out and was stopped.")
                sid = control["session"]
                permissions = self._request(control, "GET", "/permission")
                permissions = [p for p in permissions if p.get("sessionID") == sid]
                messages = self._request(control, "GET", f"/session/{sid}/message")
                assistants = [m for m in messages if m.get("info", {}).get("role") == "assistant"]
                for assistant in assistants:
                    info = assistant.get('info', {})
                    if info.get('id') and info.get('time', {}).get('completed'):
                        usage.record(settings.provider, settings.model, info.get('tokens'),
                                     event_id='run:' + run_id + ':' + info['id'], run_id=run_id,
                                     workspace=str(root), source='agent', runtime=True)
                output = "\n".join(p.get("text", "") for m in assistants for p in m.get("parts", []) if p.get("type") == "text")
                tools = [{"id": p.get("callID", p.get("id")), "tool": p.get("tool"), "state": p.get("state", {})} for m in assistants for p in m.get("parts", []) if p.get("type") == "tool"]
                self._details(run_id, output=output[-100000:], permissions=permissions, tools=tools[-30:])
                self.store.update_run(run_id, progress_message="Waiting for approval" if permissions else "Agent running")
                statuses = self._request(control, "GET", "/session/status")
                idle = statuses.get(sid, {}).get("type", "idle") == "idle"
                if not idle or permissions:
                    empty_idle = 0
                    continue
                if assistants:
                    last = assistants[-1]["info"]
                    if last.get("error"):
                        raise RuntimeError(json.dumps(last["error"])[:1500])
                    if last.get("time", {}).get("completed") and last.get("finish") not in (None, "tool-calls", "unknown"):
                        if last.get("finish") in ("length", "content-filter"):
                            raise RuntimeError(f"Agent stopped before completion: {last['finish']}")
                        outcome = classify_tools(tools)
                        result_status = outcome.pop("status")
                        self._details(run_id, **outcome)
                        result_text = output[-10000:] or "Agent finished; inspect the diff and tool results."
                        if result_status == "needs_review":
                            result_text = "Agent stopped with unresolved operations.\n" + result_text
                        commands = [f"{c['command']}: exit {c['exit']}" for c in outcome["command_results"]]
                        if commands:
                            result_text += "\n\nLatest command results:\n" + "\n".join(commands)
                        break
                empty_idle += 1
                if empty_idle >= 20:
                    raise RuntimeError("OpenCode became idle without a completed assistant response.")
        except RunCancelled:
            result_text = "Cancellation requested."
        except Exception as exc:
            result_text = str(exc)
        finally:
            cleanup_error = None
            try:
                self._stop_process(control)
            except Exception as exc:
                cleanup_error = str(exc)
                result_status, result_text = "failed", f"Runtime cleanup failed: {exc}"
            files: list[str] = []
            if baseline:
                try:
                    files, diff = collect_diff(worktree, baseline)
                    self._details(run_id, diff=diff, patch_path=str(worktree.parent / "changes.patch"))
                except Exception as exc:
                    result_status, result_text = "failed", f"Could not collect agent changes: {exc}"
            with self.lock:
                if control["stop"].is_set() and cleanup_error is None:
                    result_status, result_text = "cancelled", "Agent stopped. Partial changes remain in its worktree for review."
                self._details(run_id, permissions=[])
                self.store.update_run(run_id, status=result_status, summary=result_text, files_changed=files,
                                      finished_at=self.store._now(), progress=100, progress_message=result_status)
                self.active.pop(run_id, None)

    def _spawn(self, control: dict, command: list[str], **kwargs: Any) -> subprocess.Popen:
        with control["process_lock"]:
            if control["stop"].is_set():
                raise RunCancelled()
            # The pipe stays owned by bb-code; a crash closes it and stops the child.
            proc = subprocess.Popen([*worker_command("bb_code.process_guard"), *command],
                stdin=subprocess.PIPE, start_new_session=True, **kwargs)
            control["proc"] = proc
            return proc

    def _prepare_model(self, settings: AgentSettings, config: dict, directory: Path, control: dict) -> dict:
        if settings.provider != "ollama":
            return config
        directory.mkdir(parents=True, exist_ok=True)
        result_path = directory / "model-profile.json"
        env = {**os.environ, "BB_CODE_PREPARE_SETTINGS": settings.to_json(),
               "PYTHONPATH": str(Path(__file__).resolve().parent.parent)}
        env.pop("BB_CODE_GUARD_URL", None)
        try:
            with result_path.open("wb") as output, (directory / "model-prepare.log").open("wb") as errors:
                proc = self._spawn(control, worker_command("bb_code.model_prepare"), env=env,
                                   stdout=output, stderr=errors)
            deadline = time.monotonic() + 140
            while proc.poll() is None:
                if control["stop"].wait(.05):
                    raise RunCancelled()
                if time.monotonic() >= deadline:
                    raise RuntimeError("Model preparation timed out.")
            if control["stop"].is_set():
                raise RunCancelled()
            if proc.returncode:
                raise ValueError("Model preparation failed; check the selected model, endpoint and model-prepare.log in the run directory.")
            prepared = json.loads(result_path.read_text())
            prepared["mcp"] = config.get("mcp", {})
            return prepared
        finally:
            self._stop_process(control)
            result_path.unlink(missing_ok=True)

    def _stop_process(self, control: dict) -> None:
        with control["process_lock"]:
            proc = control.get("proc")
            if proc is None:
                return
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        # Do not hold the runner lock while waiting for the private supervisor.
        proc.wait(timeout=6)

    def cancel(self, run_id: str) -> dict[str, Any]:
        with self.lock:
            run = self.store.get_run(run_id)
            if run is None:
                raise KeyError(run_id)
            control = self.active.get(run_id)
            if not control or run["status"] in TERMINAL:
                return run
            control["stop"].set()
            self.store.update_run(run_id, status="cancelling", progress_message="Stopping agent and collecting partial changes")
            # EOF wakes the supervisor even if the worker is blocked in HTTP setup.
            with control["process_lock"]:
                proc = control.get("proc")
                if proc and proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            return self.store.get_run(run_id)

    def reply(self, run_id: str, request_id: str, reply: str) -> None:
        if reply not in {"once", "reject"}:
            raise ValueError("Approval must be once or reject.")
        with self.lock:
            control = self.active.get(run_id)
        if not control or control["stop"].is_set():
            raise ValueError("This run is no longer active.")
        with control["api_lock"]:
            if control["stop"].is_set():
                raise ValueError("This run is cancelling.")
            pending = self._request(control, "GET", "/permission")
            if not any(p.get("id") == request_id and p.get("sessionID") == control["session"] for p in pending):
                raise ValueError("Permission request is no longer pending for this run.")
            from urllib.parse import quote
            self._request(control, "POST", f"/permission/{quote(request_id, safe='')}/reply", json={"reply": reply})

    def close(self) -> None:
        with self.lock:
            self._closed = True
            controls = list(self.active.items())
        for run_id, _ in controls:
            self.cancel(run_id)
        for _, control in controls:
            control["thread"].join(timeout=70)
        with self.lock:
            # Never release ownership while a worker can still create a process.
            if not self.active and not self._lease.closed:
                fcntl.flock(self._lease, fcntl.LOCK_UN)
                self._lease.close()


_RUNNERS: dict[str, OpenCodeRunner] = {}
_RUNNERS_LOCK = threading.Lock()


def get_runner(root: Path) -> OpenCodeRunner:
    path = root.resolve() / ".bb" / "runs.json"
    with _RUNNERS_LOCK:
        if str(path) not in _RUNNERS or (_RUNNERS[str(path)]._closed and not _RUNNERS[str(path)].active):
            _RUNNERS[str(path)] = OpenCodeRunner(path)
        return _RUNNERS[str(path)]


def close_runner(root: Path) -> None:
    path = str(root.resolve() / ".bb" / "runs.json")
    with _RUNNERS_LOCK:
        runner = _RUNNERS.get(path)
    if runner:
        runner.close()
