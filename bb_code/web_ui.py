from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import errno
import subprocess
import sys
import threading
import tomllib
import webbrowser
import ast
import mimetypes
from datetime import datetime
import html as html_lib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from .http_server import WorkspaceHTTPServer as ThreadingHTTPServer
from pathlib import Path
from typing import Any
import urllib.request
import urllib.error
from urllib.parse import parse_qs, urlparse

from .diagnostics import SelfDiagnosticEngine
from .subprocess_entry import project_python
from . import task_chats
from . import workspace as ide_workspace
from . import providers, usage, project_library, mcp_connections, labs
from .model_router import ModelError, OllamaClient, OpenAICompatibleClient, AnthropicClient
from .repo_context import scan_repository
from .settings import AgentSettings, load_settings, resolve_settings, save_settings, SETTINGS_FILE
from .utils import BB_DIR, ensure_bb_dirs, read_text_safely, relative
from .buildly_mcp import buildly_mcp_status, list_available_tools
from .opencode_runner import get_runner, close_runner
from .project_memory import project_context
from .run_panel import get_run_panel

from .model_router import SUPPORTED_PROVIDERS, create_client, generate_json
from .planner import create_plan
from .settings import WORK_MODES
from .utils import context_path

# Providers considered capable enough that a failed edit shouldn't trigger an
# "escalate to a bigger model" suggestion for that mode.
STRONG_PROVIDERS = {"openai", "anthropic"}
PROVIDER_DISPLAY_NAMES = {
    "ollama": "Ollama (local)",
    "openai-compatible": "your OpenAI-compatible endpoint (e.g. Hermes)",
    "openai": "OpenAI (ChatGPT)",
    "anthropic": "Anthropic (Claude)",
}

_KEYWORD_STOPWORDS = {
    "this", "that", "with", "from", "have", "will", "should", "would", "could",
    "about", "into", "your", "file", "files", "code", "need", "needs", "please",
    "make", "using", "when", "where", "which", "there", "their", "they", "them",
    "then", "also", "just", "like", "some", "does", "function", "method", "class",
    "import", "return", "self", "true", "false", "none", "and", "the", "for",
    "are", "was", "were", "been", "being", "def", "use", "can", "add", "fix",
    "update", "want", "instead", "these", "those", "each", "more", "than",
}


SKIP_DIRS = {
    ".bb",
    ".git",
    ".hg",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "dist",
    "build",
    "node_modules",
}

TEXT_SUFFIXES = {
    ".md",
    ".py",
    ".toml",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".css",
    ".html",
    ".sh",
    ".dockerfile",
}

UI_STATE_FILE = "web_state.json"
REPORTS_DIR = "reports"
MAX_POST_BYTES = 2_000_000
K8S_MONITOR_RELATIVE_PATH = Path("integrations") / "k8s-monitor"
K8S_MONITOR_REPO_URL = "https://github.com/Buildly-Marketplace/k8s-monitor"
K8S_MONITOR_DEFAULT_URL = "http://127.0.0.1:8000/"
_k8s_monitor_proc: subprocess.Popen | None = None
_k8s_monitor_lock = threading.Lock()
STATIC_DIR = Path(__file__).resolve().parent / "static"
LOGO_PATH = STATIC_DIR / "icon.png"


class WorkspaceSession:
    def __init__(self, root: Path) -> None:
        self._lock = threading.Lock()
        self._token = secrets.token_urlsafe(32)
        self._state_root = self._resolve_workspace(root)
        self._base_root, self._root = self._load_saved_roots(self._state_root)

    @property
    def root(self) -> Path:
        with self._lock:
            return self._root

    @property
    def base_root(self) -> Path:
        with self._lock:
            return self._base_root

    @property
    def settings_root(self) -> Path:
        with self._lock:
            return self._root

    @property
    def token(self) -> str:
        return self._token

    def switch(self, path: str) -> dict[str, Any]:
        root = self._resolve_workspace(Path(path).expanduser())
        with self._lock:
            self._base_root = root
            self._root = root
            self._save_state_locked()
        return collect_session_workspace(self)

    def switch_repo(self, rel_path: str) -> dict[str, Any]:
        with self._lock:
            root = _safe_path(self._base_root, rel_path)
            if not root.exists():
                raise FileNotFoundError(rel_path)
            if not root.is_dir():
                raise ValueError("Repository path must be a directory")
            self._root = root
            self._save_state_locked()
        return collect_session_workspace(self)

    def snapshot(self) -> tuple[Path, Path]:
        with self._lock:
            return self._base_root, self._root

    def _save_state_locked(self) -> None:
        ensure_bb_dirs(self._state_root)
        state_path = self._state_root / BB_DIR / UI_STATE_FILE
        state_path.write_text(
            json.dumps(
                {
                    "base_root": str(self._base_root),
                    "active_repo": relative(self._root, self._base_root),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    @classmethod
    def _load_saved_roots(cls, state_root: Path) -> tuple[Path, Path]:
        state_path = state_root / BB_DIR / UI_STATE_FILE
        if not state_path.exists():
            return state_root, state_root
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return state_root, state_root
        if not isinstance(data, dict):
            return state_root, state_root
        base_root = cls._resolve_optional_workspace(str(data.get("base_root", ""))) or state_root
        active_repo = str(data.get("active_repo", "."))
        try:
            active_root = _safe_path(base_root, active_repo)
        except ValueError:
            active_root = base_root
        if not active_root.exists() or not active_root.is_dir():
            active_root = base_root
        return base_root, active_root

    @staticmethod
    def _resolve_workspace(path: Path) -> Path:
        root = path.resolve()
        if not root.exists():
            raise FileNotFoundError(str(path))
        if not root.is_dir():
            raise ValueError("Workspace path must be a directory")
        return root

    @classmethod
    def _resolve_optional_workspace(cls, path: str) -> Path | None:
        if not path:
            return None
        try:
            return cls._resolve_workspace(Path(path).expanduser())
        except (OSError, ValueError):
            return None


def serve_workspace(
    workspace: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    open_browser: bool = True,
) -> None:
    session = WorkspaceSession(workspace)
    if not _is_loopback_host(host):
        print("Warning: binding outside loopback exposes local workspace APIs to the network.")
    try:
        server = ThreadingHTTPServer((host, port), _make_handler(session))
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        server = _handle_port_in_use(session, host, port)
        if server is None:
            return
    url = f"http://{host}:{server.server_port}"
    if open_browser:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    print(f"Buildly Code web UI running at {url}")
    print(f"Workspace: {session.root}")
    print("Press Ctrl+C to stop.")
    previous_term = None
    if threading.current_thread() is threading.main_thread():
        def stop_server(*_):
            raise KeyboardInterrupt
        previous_term = signal.signal(signal.SIGTERM, stop_server)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        close_runner(session.settings_root)
        if previous_term is not None:
            signal.signal(signal.SIGTERM, previous_term)


def _handle_port_in_use(session: WorkspaceSession, host: str, port: int) -> ThreadingHTTPServer | None:
    listeners = find_port_listeners(port)
    print(f"Port {port} is already in use.")
    if listeners:
        print("Current listener:")
        for listener in listeners:
            command = f" {listener['command']}" if listener.get("command") else ""
            print(f"- PID {listener['pid']}{command}")
    else:
        print("Could not identify the process using the port.")

    if not _confirm("Kill the existing process and retry? [y/N] "):
        print("Not starting Buildly Code web UI.")
        return None

    if not listeners:
        print("No process was identified to kill. Try a different port with --port.")
        return None

    for listener in listeners:
        pid = int(listener["pid"])
        print(f"Stopping PID {pid}...")
        os.kill(pid, signal.SIGTERM)

    try:
        return _retry_server_bind(session, host, port)
    except OSError as exc:
        print(f"Port {port} is still unavailable: {exc}")
        print("Try a different port with --port.")
        return None


def _retry_server_bind(session: WorkspaceSession, host: str, port: int) -> ThreadingHTTPServer:
    import time

    last_error: OSError | None = None
    for _ in range(20):
        try:
            return ThreadingHTTPServer((host, port), _make_handler(session))
        except OSError as exc:
            last_error = exc
            time.sleep(0.1)
    if last_error is not None:
        raise last_error
    raise OSError("Port did not become available")


def _confirm(prompt: str) -> bool:
    try:
        answer = input(prompt)
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def find_port_listeners(port: int) -> list[dict[str, str]]:
    try:
        completed = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []

    if completed.returncode != 0:
        return []

    listeners: list[dict[str, str]] = []
    seen: set[str] = set()
    for line in completed.stdout.splitlines():
        if not line.startswith("p"):
            continue
        pid = line[1:].strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        listeners.append({"pid": pid, "command": _process_command(pid)})
    return listeners


def _process_command(pid: str) -> str:
    try:
        completed = subprocess.run(
            ["ps", "-p", pid, "-o", "command="],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def application_root() -> Path:
    return Path(__file__).resolve().parents[1]


def k8s_monitor_integration_status(app_root: Path | None = None) -> dict[str, Any]:
    root = app_root or application_root()
    path = root / K8S_MONITOR_RELATIVE_PATH
    installed = path.exists() and path.is_dir() and (path / "main.py").exists()
    status: dict[str, Any] = {
        "name": "ForgeOps / k8s-monitor",
        "installed": installed,
        "path": relative(path, root),
        "repository": K8S_MONITOR_REPO_URL,
        "dashboardUrl": K8S_MONITOR_DEFAULT_URL,
        "docsUrl": f"{K8S_MONITOR_REPO_URL}#readme",
        "installCommand": "git submodule update --init --recursive integrations/k8s-monitor",
        "startCommands": [
            "cd integrations/k8s-monitor && python main.py",
            "cd integrations/k8s-monitor && docker compose -f ops/docker-compose.yml up",
        ],
        "notes": [
            "Buildly Code links to ForgeOps when the submodule is installed.",
            "Buildly Code does not start ForgeOps automatically because it can read Kubernetes credentials.",
        ],
    }
    if not installed:
        return status

    buildly_yaml = path / "BUILDLY.yaml"
    if buildly_yaml.exists():
        status["manifest"] = relative(buildly_yaml, root)
    status["commit"] = _git_value(path, ["rev-parse", "--short", "HEAD"])
    status["branch"] = _git_value(path, ["rev-parse", "--abbrev-ref", "HEAD"])
    status["healthUrl"] = K8S_MONITOR_DEFAULT_URL.rstrip("/") + "/health"
    status["running"] = _k8s_monitor_health_check(status["healthUrl"])
    return status


def _k8s_monitor_health_check(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
            return resp.status == 200
    except Exception:
        return False


def start_k8s_monitor(app_root: Path | None = None) -> dict[str, Any]:
    global _k8s_monitor_proc
    root = app_root or application_root()
    path = root / K8S_MONITOR_RELATIVE_PATH
    if not (path / "main.py").exists():
        return {"started": False, "error": "k8s-monitor is not installed"}
    with _k8s_monitor_lock:
        if _k8s_monitor_proc is not None and _k8s_monitor_proc.poll() is None:
            return {"started": True, "already_running": True, "dashboardUrl": K8S_MONITOR_DEFAULT_URL}
        try:
            proc = subprocess.Popen(
                [project_python(path), "main.py"],
                cwd=str(path),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return {"started": False, "error": str(exc)}
        _k8s_monitor_proc = proc
    return {"started": True, "pid": proc.pid, "dashboardUrl": K8S_MONITOR_DEFAULT_URL}


def stop_k8s_monitor() -> dict[str, Any]:
    global _k8s_monitor_proc
    with _k8s_monitor_lock:
        if _k8s_monitor_proc is None or _k8s_monitor_proc.poll() is not None:
            _k8s_monitor_proc = None
            return {"stopped": True, "was_running": False}
        pid = _k8s_monitor_proc.pid
        _k8s_monitor_proc.terminate()
        try:
            _k8s_monitor_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _k8s_monitor_proc.kill()
            _k8s_monitor_proc.wait()
        _k8s_monitor_proc = None
    return {"stopped": True, "pid": pid}


def _git_value(path: Path, args: list[str]) -> str:
    try:
        completed = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def collect_workspace(root: Path) -> dict[str, Any]:
    return {
        "root": str(root),
        "baseRoot": str(root),
        "activeRepo": ".",
        "name": root.name,
        "repos": find_repositories(root),
        "tree": build_tree(root),
        "settings": resolve_settings(root).to_json(),
    }


def collect_session_workspace(session: WorkspaceSession) -> dict[str, Any]:
    base_root, root = session.snapshot()
    return {
        "root": str(root),
        "baseRoot": str(base_root),
        "activeRepo": relative(root, base_root),
        "name": root.name,
        "repos": find_repositories(base_root),
        "tree": build_tree(root),
        "settings": resolve_settings(root).to_json(),
    }


def find_repositories(root: Path, limit: int = 30) -> list[dict[str, str]]:
    repos: list[dict[str, str]] = []
    for path in [root, *sorted(p for p in root.iterdir() if p.is_dir())]:
        if len(repos) >= limit:
            break
        if path.name in SKIP_DIRS or path.name.startswith(".pytest"):
            continue
        if any((path / marker).exists() for marker in (".git", "pyproject.toml", "package.json", "README.md")):
            repos.append({"name": path.name, "path": relative(path, root)})
    return repos


def build_tree(root: Path, max_entries: int = 300) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []

    def walk(directory: Path, depth: int) -> list[dict[str, Any]]:
        children: list[dict[str, Any]] = []
        if len(entries) >= max_entries or depth > 4:
            return children
        for child in sorted(directory.iterdir(), key=lambda item: (item.is_file(), item.name.lower())):
            if len(entries) >= max_entries:
                break
            if child.name in SKIP_DIRS:
                continue
            if child.is_symlink() and child.is_dir():
                continue
            rel = relative(child, root)
            node = {
                "name": child.name,
                "path": rel,
                "type": "dir" if child.is_dir() else "file",
            }
            entries.append(node)
            if child.is_dir():
                node["children"] = walk(child, depth + 1)
            children.append(node)
        return children

    return walk(root, 0)


def read_workspace_file(root: Path, rel_path: str) -> dict[str, str]:
    path = _safe_path(root, rel_path)
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(rel_path)
    if not _is_text_file(path):
        return {"path": relative(path, root), "content": "[binary or unsupported file]", "language": "text"}
    return {
        "path": relative(path, root),
        "content": read_text_safely(path, max_chars=40_000),
        "language": _language(path),
    }


def write_workspace_file(root: Path, rel_path: str, content: str) -> dict[str, str]:
    path = _safe_path(root, rel_path)
    if path.exists() and not path.is_file():
        raise ValueError("Path is not a file")
    if path.name in SKIP_DIRS or any(part in SKIP_DIRS for part in path.relative_to(root.resolve()).parts):
        raise ValueError("Refusing to write skipped workspace path")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {"path": relative(path, root), "status": "updated"}


def search_workspace(root: Path, query: str, max_results: int = 80) -> dict[str, Any]:
    if not query.strip():
        return {"results": []}
    needle = query.lower()
    results: list[dict[str, Any]] = []
    for path in _iter_text_files(root):
        if len(results) >= max_results:
            break
        rel_path = relative(path, root)
        if needle in path.name.lower():
            results.append({"path": rel_path, "line": 0, "text": path.name})
        content = read_text_safely(path, max_chars=60_000)
        for index, line in enumerate(content.splitlines(), start=1):
            if len(results) >= max_results:
                break
            if needle in line.lower():
                results.append({"path": rel_path, "line": index, "text": line.strip()[:240]})
    return {"results": results}


def _extract_keywords(message: str, limit: int = 5) -> list[str]:
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", message)
    keywords: list[str] = []
    for word in words:
        lower = word.lower()
        if lower in _KEYWORD_STOPWORDS or lower in keywords:
            continue
        keywords.append(lower)
        if len(keywords) >= limit:
            break
    return keywords


def select_candidate_files(root: Path, message: str, open_files: list[str], limit: int = 8) -> list[str]:
    """Files bb-code should read in full for an Agent-mode request.

    Starts from whatever the user has open (most authoritative), then fills in
    with files discovered by searching the repo for keywords in the request, so
    the agent isn't limited to only files someone happened to have open already.
    """
    candidates = [path for path in open_files if path]
    scores: dict[str, int] = {}
    for keyword in _extract_keywords(message):
        for hit in search_workspace(root, keyword, max_results=25).get("results", []):
            path = hit.get("path")
            if path:
                scores[path] = scores.get(path, 0) + 1
    for path, _hits in sorted(scores.items(), key=lambda item: item[1], reverse=True):
        if len(candidates) >= limit:
            break
        if path not in candidates:
            candidates.append(path)
    return candidates[:limit]


def git_status(root: Path) -> dict[str, str]:
    try:
        completed = subprocess.run(
            ["git", "status", "--short"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unavailable", "output": str(exc)}
    if completed.returncode != 0:
        return {"status": "unavailable", "output": completed.stderr.strip() or "Not a git repository."}
    return {"status": "ok", "output": completed.stdout.strip() or "Working tree clean."}


def run_tests(root: Path) -> dict[str, str]:
    try:
        completed = subprocess.run(
            [project_python(root), "-m", "pytest", "-q"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "error", "output": str(exc)}
    output = "\n".join(part for part in (completed.stdout, completed.stderr) if part.strip())
    return {"status": "pass" if completed.returncode == 0 else "fail", "output": output}


def kubectl_diagnostics(root: Path) -> dict[str, Any]:
    kubectl_path = shutil.which("kubectl")
    gcloud_path = shutil.which("gcloud")
    diagnostics: dict[str, Any] = {
        "tools": {
            "kubectl": kubectl_path or "not found",
            "gcloud": gcloud_path or "not found",
        },
        "contexts": [],
        "currentContext": "",
        "cluster": {},
        "workloads": [],
        "services": [],
        "pods": [],
        "repoMatches": [],
        "githubActions": scan_github_actions_deployments(root),
        "notes": [],
    }

    if gcloud_path:
        diagnostics["gcloud"] = {
            "project": _run_tool([gcloud_path, "config", "get-value", "project"]),
            "account": _run_tool([gcloud_path, "config", "get-value", "account"]),
        }
    else:
        diagnostics["notes"].append("gcloud was not found on PATH.")

    if not kubectl_path:
        diagnostics["notes"].append("kubectl was not found on PATH.")
        return diagnostics

    contexts = _run_tool([kubectl_path, "config", "get-contexts", "-o", "name"])
    diagnostics["contexts"] = [line.strip() for line in contexts.get("stdout", "").splitlines() if line.strip()]
    current = _run_tool([kubectl_path, "config", "current-context"])
    diagnostics["currentContext"] = current.get("stdout", "").strip()
    if current.get("status") != "ok":
        diagnostics["notes"].append("kubectl has no current context or cannot read kubeconfig.")
        return diagnostics

    diagnostics["cluster"] = _compact_tool_result(_run_tool([kubectl_path, "cluster-info"]))
    namespaces = _kubectl_json(kubectl_path, ["get", "namespaces", "-o", "json"])
    pods = _kubectl_json(kubectl_path, ["get", "pods", "-A", "-o", "json"])
    deployments = _kubectl_json(kubectl_path, ["get", "deployments", "-A", "-o", "json"])
    services = _kubectl_json(kubectl_path, ["get", "services", "-A", "-o", "json"])

    diagnostics["namespaces"] = [
        item.get("metadata", {}).get("name", "")
        for item in namespaces.get("items", [])
        if item.get("metadata", {}).get("name")
    ]
    diagnostics["pods"] = summarize_pods(pods)
    diagnostics["workloads"] = summarize_deployments(deployments)
    diagnostics["services"] = summarize_services(services)
    diagnostics["repoMatches"] = match_workloads_to_repos(root, diagnostics["workloads"], diagnostics["pods"])
    return diagnostics


def _run_tool(command: list[str], timeout: int = 20) -> dict[str, str]:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "error", "stdout": "", "stderr": str(exc)}
    return {
        "status": "ok" if completed.returncode == 0 else "fail",
        "stdout": completed.stdout.strip(),
        "stderr": completed.stderr.strip(),
    }


def _compact_tool_result(result: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in result.items() if value}


def _kubectl_json(kubectl_path: str, args: list[str]) -> dict[str, Any]:
    result = _run_tool([kubectl_path, *args])
    if result.get("status") != "ok":
        return {"items": [], "error": result.get("stderr") or result.get("stdout", "")}
    try:
        data = json.loads(result.get("stdout", "") or "{}")
    except json.JSONDecodeError:
        return {"items": [], "error": "kubectl returned invalid JSON."}
    return data if isinstance(data, dict) else {"items": []}


def summarize_pods(data: dict[str, Any]) -> list[dict[str, Any]]:
    pods: list[dict[str, Any]] = []
    for item in data.get("items", []):
        metadata = item.get("metadata", {})
        spec = item.get("spec", {})
        status = item.get("status", {})
        pods.append(
            {
                "namespace": metadata.get("namespace", ""),
                "name": metadata.get("name", ""),
                "phase": status.get("phase", ""),
                "node": spec.get("nodeName", ""),
                "owners": [
                    {"kind": owner.get("kind", ""), "name": owner.get("name", "")}
                    for owner in metadata.get("ownerReferences", [])
                ],
                "labels": metadata.get("labels", {}),
                "images": [container.get("image", "") for container in spec.get("containers", []) if container.get("image")],
                "restarts": sum(
                    int(container.get("restartCount", 0))
                    for container in status.get("containerStatuses", [])
                    if isinstance(container, dict)
                ),
            }
        )
    return pods


def summarize_deployments(data: dict[str, Any]) -> list[dict[str, Any]]:
    workloads: list[dict[str, Any]] = []
    for item in data.get("items", []):
        metadata = item.get("metadata", {})
        spec = item.get("spec", {})
        status = item.get("status", {})
        pod_spec = spec.get("template", {}).get("spec", {})
        workloads.append(
            {
                "kind": "Deployment",
                "namespace": metadata.get("namespace", ""),
                "name": metadata.get("name", ""),
                "replicas": spec.get("replicas", 0),
                "available": status.get("availableReplicas", 0),
                "labels": metadata.get("labels", {}),
                "selector": spec.get("selector", {}).get("matchLabels", {}),
                "images": [container.get("image", "") for container in pod_spec.get("containers", []) if container.get("image")],
            }
        )
    return workloads


def summarize_services(data: dict[str, Any]) -> list[dict[str, Any]]:
    services: list[dict[str, Any]] = []
    for item in data.get("items", []):
        metadata = item.get("metadata", {})
        spec = item.get("spec", {})
        services.append(
            {
                "namespace": metadata.get("namespace", ""),
                "name": metadata.get("name", ""),
                "type": spec.get("type", ""),
                "selector": spec.get("selector", {}),
                "ports": [
                    {
                        "port": port.get("port"),
                        "targetPort": port.get("targetPort"),
                        "protocol": port.get("protocol", ""),
                    }
                    for port in spec.get("ports", [])
                ],
            }
        )
    return services


def match_workloads_to_repos(root: Path, workloads: list[dict[str, Any]], pods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    repo_names = [path.name for path in root.iterdir() if path.is_dir() and path.name not in SKIP_DIRS]
    matches: list[dict[str, Any]] = []
    for workload in workloads:
        haystack = " ".join([workload.get("name", ""), *workload.get("images", [])]).lower()
        matched = [name for name in repo_names if name.lower().replace("_", "-") in haystack or name.lower() in haystack]
        if matched:
            matches.append(
                {
                    "workload": f"{workload.get('namespace')}/{workload.get('name')}",
                    "repos": matched,
                    "images": workload.get("images", []),
                }
            )
    for pod in pods:
        haystack = " ".join([pod.get("name", ""), *pod.get("images", [])]).lower()
        matched = [name for name in repo_names if name.lower().replace("_", "-") in haystack or name.lower() in haystack]
        if matched:
            matches.append(
                {
                    "pod": f"{pod.get('namespace')}/{pod.get('name')}",
                    "repos": matched,
                    "images": pod.get("images", []),
                }
            )
    return matches[:80]


def scan_github_actions_deployments(root: Path) -> list[dict[str, Any]]:
    workflows: list[dict[str, Any]] = []
    for workflow in sorted(root.rglob(".github/workflows/*")):
        if not workflow.is_file() or workflow.suffix.lower() not in {".yml", ".yaml"}:
            continue
        if any(part in SKIP_DIRS for part in workflow.relative_to(root).parts):
            continue
        content = read_text_safely(workflow, max_chars=80_000)
        lowered = content.lower()
        signals = [
            signal
            for signal in ("kubectl", "gcloud", "helm", "kustomize", "docker", "artifact registry", "gke", "cloud run")
            if signal in lowered
        ]
        if signals:
            workflows.append(
                {
                    "path": relative(workflow, root),
                    "signals": signals,
                    "snippet": "\n".join(
                        line.strip()
                        for line in content.splitlines()
                        if any(signal in line.lower() for signal in signals)
                    )[:1200],
                }
            )
    return workflows[:80]


def lint_workspace_file(root: Path, rel_path: str) -> dict[str, Any]:
    path = _safe_path(root, rel_path)
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(rel_path)
    if not _is_text_file(path):
        return {"path": relative(path, root), "language": "text", "diagnostics": []}

    content = read_text_safely(path, max_chars=500_000)
    language = _language(path)
    diagnostics: list[dict[str, Any]] = []
    was_truncated = content.endswith("\n\n[truncated]\n")

    if was_truncated:
        diagnostics.append(
            {
                "severity": "hint",
                "line": 1,
                "message": "File is too large for syntax linting in the web UI.",
            }
        )
    elif language == "python":
        try:
            ast.parse(content, filename=relative(path, root))
        except SyntaxError as exc:
            diagnostics.append(
                {
                    "severity": "error",
                    "line": exc.lineno or 1,
                    "message": exc.msg,
                }
            )
    elif language in {"javascript", "typescript"}:
        diagnostics.extend(_lint_javascript_like(content))

    for line_number, line in enumerate(content.splitlines(), start=1):
        if line.rstrip() != line:
            diagnostics.append(
                {
                    "severity": "warning",
                    "line": line_number,
                    "message": "Trailing whitespace.",
                }
            )
        if len(line) > 120:
            diagnostics.append(
                {
                    "severity": "hint",
                    "line": line_number,
                    "message": "Line is longer than 120 characters.",
                }
            )

    return {"path": relative(path, root), "language": language, "diagnostics": diagnostics}


def settings_payload(root: Path) -> dict[str, Any]:
    settings = resolve_settings(root)
    payload = {
        "settings": json.loads(settings.to_json()),
        "path": relative(settings_path_for_display(root), root),
        "apiKeyAvailable": bool(os.getenv(settings.api_key_env_var)),
    }
    payload.update(buildly_mcp_status(settings))
    try:
        from .opencode import opencode_status
        payload["opencode"] = opencode_status()
    except Exception as exc:  # noqa: BLE001
        payload["opencode"] = {
            "installed": False,
            "error": f"{exc}",
            "version": None,
            "auth_configured": False,
        }
    return payload


def settings_path_for_display(root: Path) -> Path:
    return root / BB_DIR / SETTINGS_FILE


def _opencode_status_payload(root: Path) -> dict[str, Any]:
    opencode: dict[str, Any] = {}
    try:
        from .opencode import opencode_status
        opencode = opencode_status()
    except Exception as exc:  # noqa: BLE001
        opencode = {"error": f"{exc}", "installed": False, "auth_configured": False}
    runs = []
    try:
        runs = get_runner(root).store.recent_runs(limit=25)
    except Exception:  # noqa: BLE001
        pass
    return {"opencode": opencode, "runs": runs}


def update_settings(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    current = load_settings(root)
    provider = str(payload.get("provider", current.provider)).strip() or "ollama"
    if provider not in {"ollama", "openai-compatible", "openai", "anthropic", "xai", "buildly", "buster", "buildly/buster"}:
        raise ValueError("Unsupported provider")
    timeout = int(payload.get("timeout_seconds", current.timeout_seconds))
    if timeout < 1:
        raise ValueError("Timeout must be positive")
    settings = current.with_overrides(
        provider=provider,
        ollama_url=str(payload.get("ollama_url", current.ollama_url)).strip(),
        api_base_url=str(payload.get("api_base_url", current.api_base_url)).strip(),
        api_key_env_var=str(payload.get("api_key_env_var", current.api_key_env_var)).strip() or "OPENAI_API_KEY",
        model=str(payload.get("model", current.model)).strip() or current.model,
        timeout_seconds=timeout,
        buildly_mcp_url=str(payload.get("buildly_mcp_url", current.buildly_mcp_url)).strip(),
        buildly_mcp_local_command=str(payload.get("buildly_mcp_local_command", current.buildly_mcp_local_command)).strip(),
        providers=_clean_provider_overrides(payload.get("providers"), current.providers),
        mode_providers=_clean_mode_providers(payload.get("mode_providers"), current.mode_providers),
    )
    save_settings(root, settings)
    return settings_payload(root)


def _clean_provider_overrides(
    raw: Any, fallback: dict[str, dict[str, str]]
) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        return fallback
    cleaned: dict[str, dict[str, str]] = {}
    for provider_name, overrides in raw.items():
        if not isinstance(overrides, dict):
            continue
        fields = {str(key): str(value).strip() for key, value in overrides.items() if str(value).strip()}
        if fields:
            cleaned[str(provider_name)] = fields
    return cleaned


def _clean_mode_providers(raw: Any, fallback: dict[str, str]) -> dict[str, str]:
    if not isinstance(raw, dict):
        return fallback
    cleaned: dict[str, str] = {}
    for mode, provider_name in raw.items():
        provider_name = str(provider_name or "").strip()
        if mode in WORK_MODES and provider_name in SUPPORTED_PROVIDERS:
            cleaned[str(mode)] = provider_name
    return cleaned


def test_model_settings(root: Path, payload: dict[str, Any]) -> dict[str, str]:
    settings = AgentSettings.from_dict(payload) if payload else resolve_settings(root)
    try:
        client = model_client(settings)
        token = usage.CONTEXT.set({"workspace":str(root),"source":"connection-test"})
        try:
            response = client.generate("Reply with exactly: ok")
        finally:
            usage.CONTEXT.reset(token)
    except ModelError as exc:
        return {"status": "fail", "output": str(exc)}
    return {"status": "pass", "output": response}


def list_model_settings(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    settings = AgentSettings.from_dict(payload) if payload else resolve_settings(root)
    try:
        client = model_client(settings)
        models = client.list_models()
    except ModelError as exc:
        return {"status": "fail", "models": [], "output": str(exc)}
    output = f"Found {len(models)} model{'s' if len(models) != 1 else ''}."
    return {"status": "pass", "models": models, "output": output}


def model_client(settings: AgentSettings) -> OllamaClient | OpenAICompatibleClient:
    if settings.provider == "ollama":
        return OllamaClient(
            think=settings.think, num_ctx=settings.num_ctx,
            base_url=settings.ollama_url,
            model=settings.model,
            timeout_seconds=settings.timeout_seconds,
        )
    if settings.provider == "anthropic":
        return AnthropicClient(model=settings.model, timeout_seconds=settings.timeout_seconds)
    if settings.provider in {"openai", "xai"}:
        return OpenAICompatibleClient(base_url=providers.PROVIDERS[settings.provider]['base_url'], model=settings.model,
                                     provider_name=settings.provider, api_key_env_var=providers.PROVIDERS[settings.provider]['env'],
                                     timeout_seconds=settings.timeout_seconds)
    if settings.provider == "openai-compatible":
        if not settings.api_base_url:
            raise ModelError("Remote API base URL is required for openai-compatible provider.")
        return OpenAICompatibleClient(
            base_url=settings.api_base_url,
            model=settings.model,
            api_key_env_var=settings.api_key_env_var,
            timeout_seconds=settings.timeout_seconds,
        )
    raise ModelError(f"Unsupported provider `{settings.provider}`.")


def model_client_for_mode(settings: AgentSettings, mode: str):
    if mode not in settings.mode_providers and settings.provider not in settings.providers:
        if settings.provider == "ollama":
            config = settings.provider_config_for_mode(mode)
            settings = settings.with_overrides(think=config.think, timeout_seconds=config.timeout_seconds)
        return model_client(settings)
    return create_client(settings.provider_config_for_mode(mode))


def _lint_javascript_like(content: str) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    pairs = {"(": ")", "[": "]", "{": "}"}
    closing = {value: key for key, value in pairs.items()}
    stack: list[tuple[str, int]] = []
    in_string: str | None = None
    escaped = False

    for line_number, line in enumerate(content.splitlines(), start=1):
        for char in line:
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == in_string:
                    in_string = None
                continue
            if char in {"'", '"', "`"}:
                in_string = char
            elif char in pairs:
                stack.append((char, line_number))
            elif char in closing:
                if not stack or stack[-1][0] != closing[char]:
                    diagnostics.append(
                        {
                            "severity": "error",
                            "line": line_number,
                            "message": f"Unmatched `{char}`.",
                        }
                    )
                else:
                    stack.pop()
    for char, line_number in stack[-5:]:
        diagnostics.append(
            {
                "severity": "error",
                "line": line_number,
                "message": f"Unclosed `{char}`.",
            }
        )
    return diagnostics


def build_agent_prompt(root: Path, message: str, mode: str, open_files: list[str]) -> str:
    context = scan_repository(root).to_markdown()
    explorer_context = build_explorer_context(root)
    cloud_inventory = collect_cloud_native_inventory(root)
    files: list[str] = []
    for rel_path in open_files[:6]:
        try:
            file_data = read_workspace_file(root, rel_path)
        except (FileNotFoundError, ValueError):
            continue
        files.append(f"### {file_data['path']}\n```{file_data['language']}\n{file_data['content']}\n```")

    mode_instruction = {
        "plan": "Return an implementation plan with risks, tests, and documentation updates.",
        "debug": "Diagnose the issue, identify likely causes, and suggest safe next checks.",
        "hints": "Provide concise inline code hints without rewriting whole files.",
        "agent": (
            "Act as an approval-gated coding agent: do the requested work by producing real edits to "
            "the candidate files shown below, then briefly explain what each change does. Only fall back "
            "to describing what should change, without producing edits, if the request is genuinely too "
            "large or ambiguous to edit safely right now — in that case say so plainly and say a plan or "
            "a stronger model provider is needed."
        ),
    }.get(mode, "Help the user safely understand and improve the codebase.")

    return f"""You are Buildly Code, a coding assistant embedded directly in a local web IDE with live filesystem access.

## FILESYSTEM & WORKING DIRECTORY
Current working directory: {root}

The Explorer context below IS the live filesystem view captured from disk right now.
Do NOT say you cannot see the filesystem or directory structure — you can. Use the data below.
Do NOT say you "do not have a file system view" — the file tree is provided in full.
If a path or file is listed in the Explorer context, it exists on disk.

{explorer_context}

## OPEN FILES (full content)
{chr(10).join(files) if files else "No files are currently open."}

## REPOSITORY SUMMARY
{context}

## CLOUD-NATIVE INVENTORY
Cloud-native service inventory:
{json.dumps(cloud_inventory, indent=2)}

## DIRECTIVES
- Mode: {mode}
- {mode_instruction}
- Treat the Explorer context as authoritative.
- Never claim you cannot access files whose content is included above.
- Do not say you cannot access them.
- Never apologize for lacking filesystem access — you have it through the context above.
- Do not claim that you edited files unless the system explicitly confirms apply success.
- In Agent mode, you must attempt real, machine-applicable edits so the UI can apply them with approval —
  do not stop at a description of the change unless the task is genuinely too large/ambiguous to edit safely.
- Do not propose background daemons or autonomous loops.
- In Agent mode, name the specific files that should change and explain why.
- Ask for user approval before any destructive or broad change.
- Follow the Buildly way: Python-first, Docker-first, ops/startup.sh, no Makefiles, devdocs updates, minimal useful tests.
- For multi-repo or microservice workspaces, treat each top-level folder as a candidate service.
- If the user names an existing service, focus on it rather than scaffolding a new one.

## USER MESSAGE
{message}
"""


def build_explorer_context(root: Path) -> str:
    workspace = collect_workspace(root)
    lines = [
        f"Explorer root: `{workspace['root']}`",
        f"Workspace name: `{workspace['name']}`",
        "",
        "Visible repos/services:",
    ]
    repos = workspace.get("repos", [])
    if repos:
        for repo in repos:
            lines.append(f"- `{repo['path']}` ({repo['name']})")
    else:
        lines.append("- No repo markers found, but top-level folders below may still be services.")

    lines.extend(["", "Top-level Explorer entries:"])
    for node in workspace.get("tree", [])[:80]:
        suffix = "/" if node.get("type") == "dir" else ""
        lines.append(f"- `{node['path']}{suffix}`")
        for child in node.get("children", [])[:12]:
            child_suffix = "/" if child.get("type") == "dir" else ""
            lines.append(f"  - `{child['path']}{child_suffix}`")
    return "\n".join(lines)


def build_edit_suggestion_prompt(root: Path, message: str, candidate_files: list[str]) -> str:
    files: list[str] = []
    for rel_path in candidate_files:
        try:
            file_data = read_workspace_file(root, rel_path)
        except (FileNotFoundError, ValueError):
            continue
        files.append(f"### {file_data['path']}\n```{file_data['language']}\n{file_data['content']}\n```")

    explorer_context = build_explorer_context(root)

    return f"""You are Buildly Code preparing approval-gated file edits.

Return JSON only. No Markdown. No prose outside JSON.

Schema:
{{
  "status": "applied" | "needs_plan" | "unable",
  "edits": [
    {{
      "path": "relative/path",
      "summary": "short human-readable change summary",
      "find": "exact text to replace",
      "replace": "replacement text"
    }}
  ],
  "notes": ["short note"]
}}

Rules:
- Do the work directly with edits whenever the request is a well-scoped change to one of the files
  shown below. Set "status" to "applied" and return real edits — do not just explain what to do.
- Only propose edits for files that exist in the workspace and whose full content is shown below.
  Do not guess at file content you cannot see.
- Prefer exact find/replace edits for small changes.
- For insertions, use "find" as the nearby exact text and "replace" as that same text plus the insertion.
- If a full file rewrite is truly needed, use "content" with the full replacement file content.
- Do every part of the request. If it asks for changes in several files (e.g. code and its test),
  return edits for each of those files — a partial change is a failed change.
- Keep changes minimal and directly related to the user request. Do not include destructive changes.
- If the request needs more than about 5 files changed, spans multiple services, or involves an
  architecture/design decision that should be reviewed before touching code, do NOT attempt edits.
  Return {{"status": "needs_plan", "edits": [], "notes": ["one short reason"]}} instead.
- If the request is small in scope but you cannot produce a confident edit because the relevant
  file's content isn't shown below, return {{"status": "unable", "edits": [], "notes": ["which file(s)
  you would need to see"]}}.

Workspace Explorer context:
{explorer_context}

User request:
{message}

Candidate files (their full current content, considered even if the user did not manually open them):
{chr(10).join(files) if files else "No related files were found in the workspace for this request."}
"""


def start_agent_run(root: Path, payload: dict[str, Any], settings_root: Path | None = None) -> dict[str, Any]:
    settings_root = settings_root or root
    task = str(payload.get("task", payload.get("message", ""))).strip()
    if not task or len(task) > 32000:
        raise ValueError("Enter an agent task between 1 and 32000 characters.")
    settings = resolve_settings(settings_root)
    if settings.mode_providers.get("agent"):
        config = settings.provider_config_for_mode("agent")
        settings = settings.with_overrides(provider=config.provider, model=config.model,
            api_base_url=config.base_url if config.provider != "ollama" else "",
            ollama_url=config.base_url if config.provider == "ollama" else settings.ollama_url,
            api_key_env_var=config.api_key_env_var)
    if payload.get("thread"):
        return get_runner(settings_root).start(root, task, settings, thread_id=payload["thread"])
    return get_runner(settings_root).start(root, task, settings)


def chat_with_model(root: Path, payload: dict[str, Any], settings_root: Path | None = None) -> dict[str, Any]:
    mode = str(payload.get("mode", "agent"))
    if mode == "agent" and payload.get("suggestOnly") is not True:
        return {"role": "assistant", "run": start_agent_run(root, payload, settings_root)}
    if mode not in WORK_MODES:
        raise ValueError("Unsupported chat mode")
    settings = resolve_settings(settings_root or root)
    message = str(payload.get("message", ""))
    open_files = [str(item) for item in payload.get("openFiles", []) if isinstance(item, str)]


    candidate_files = select_candidate_files(root, message, open_files) if mode == "agent" else open_files

    prompt = build_agent_prompt(root, message, mode, candidate_files)
    key = payload.get("thread", "")
    history = get_run_panel((settings_root or root) / ".bb/runs.json").list_runs()
    continuity, _ = project_context(root, [r for r in history if (r.get("details") or {}).get("thread_id", "") == key])
    if key:
        continuity += task_chats.context(root, key)
    prompt += "\n" + continuity
    try:
        token = usage.CONTEXT.set({'workspace':str(root),'source':mode})
        try:
            client = model_client_for_mode(settings, mode)
            if mode == "plan" and isinstance(client, OllamaClient):
                from . import plan_retry

                answer, retried = plan_retry.generate(client, prompt, message, continuity)
                response = normalize_chat_response(answer)
                if retried:
                    response = "Retried with less context after a timeout. Verify file references.\n\n" + response
            else:
                response = normalize_chat_response(client.generate(prompt))
        finally:
            usage.CONTEXT.reset(token)
    except ModelError as exc:
        return {"role": "assistant", "content": f"Model error: {exc}", "edits": []}

    edits: list[dict[str, str]] = []
    if mode == "agent":
        edit_prompt = build_edit_suggestion_prompt(root, message, candidate_files)
        status = "unable"
        notes: list[str] = []
        try:
            edit_response = generate_json(client, edit_prompt)
            edits = parse_edit_suggestions(root, edit_response)
            status, notes = parse_edit_status(edit_response)
            if not edits and status not in {"needs_plan", "unable"}:
                retry_prompt = (
                    "Convert the following draft into the exact JSON schema requested earlier. "
                    "Return JSON only, no markdown, no prose.\n\n"
                    f"Draft response:\n{response}\n"
                )
                retry_response = generate_json(client, retry_prompt)
                edits = parse_edit_suggestions(root, retry_response)
                if edits:
                    status, notes = parse_edit_status(retry_response)
        except ModelError:
            edits = []
            status = "unable"

        if edits:
            status = "applied"
        elif status not in {"needs_plan", "unable"}:
            status = "unable"

        if status == "needs_plan":
            response = _augment_with_plan(root, message, client, response, notes)
        elif status == "unable":
            response = _augment_with_escalation(settings, mode, response, notes)

    return {"role": "assistant", "content": response, "edits": edits}


def _augment_with_plan(root: Path, message: str, client: Any, response: str, notes: list[str]) -> str:
    reason = f" ({notes[0]})" if notes else ""
    try:
        target_context = context_path(root)
        if target_context.exists():
            context_markdown = target_context.read_text(encoding="utf-8")
        else:
            context_markdown = scan_repository(root).to_markdown()
        plan_path = create_plan(root, message, context_markdown, client)
    except ModelError as exc:
        return (
            f"{response}\n\n---\nThis looks like a multi-file or higher-risk change{reason}, so I held off "
            f"on direct edits, but I could not generate a plan automatically either: {exc}. Try `bb-code plan "
            f'"{message}"` once that is resolved.'
        )
    return (
        f"{response}\n\n---\nThis looks like a multi-file or higher-risk change{reason}, so instead of editing "
        f"files directly I generated an implementation plan: `{relative(plan_path, root)}`. Review it, then ask "
        f"me to implement a specific step and I will make that edit directly."
    )


def _augment_with_escalation(settings: AgentSettings, mode: str, response: str, notes: list[str]) -> str:
    reason = f" ({notes[0]})" if notes else ""
    current_provider = settings.provider_for_mode(mode)
    if current_provider in STRONG_PROVIDERS:
        return (
            f"{response}\n\n---\nI could not produce a confident, grounded edit for this request{reason}. "
            f"Try opening or naming the specific file(s) that need to change, or narrow the request."
        )
    alternatives = [name for name in ("anthropic", "openai") if name != current_provider]
    alternatives_text = " or ".join(PROVIDER_DISPLAY_NAMES[name] for name in alternatives)
    current_label = PROVIDER_DISPLAY_NAMES.get(current_provider, current_provider)
    return (
        f"{response}\n\n---\nI could not produce a confident, grounded edit for this request{reason} using "
        f"the current Agent-mode provider ({current_label}). If this keeps happening, assign a more capable "
        f"provider to Agent mode in Settings — {alternatives_text} — or a larger self-hosted "
        f"OpenAI-compatible model, or open the specific file(s) that need to change so there is concrete "
        f"content to edit."
    )


def normalize_chat_response(raw: str) -> str:
    text = raw.strip()
    match = re.search(r"(?s)```(?:json)?\s*(\{.*\})\s*```", text)
    if match:
        text = match.group(1)
    if text.startswith("{") and text.endswith("}"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return raw.strip()
        response = data.get("response") or data.get("content") or data.get("message")
        if isinstance(response, str):
            return response.strip()
        notes = data.get("notes")
        if isinstance(notes, list) and all(isinstance(item, str) for item in notes):
            return "\n".join(item.strip() for item in notes if item.strip())
        return "The model returned structured JSON instead of a plain chat response, so Buildly Code hid the raw object. Try the request again or switch to Plan, Debug, or Hints mode."
    return raw.strip()


def parse_edit_suggestions(root: Path, raw: str) -> list[dict[str, str]]:
    text = raw.strip()
    match = re.search(r"(?s)```(?:json)?\s*(\{.*\})\s*```", text)
    if match:
        text = match.group(1)
    elif "{" in text and "}" in text:
        text = text[text.find("{") : text.rfind("}") + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    edits = data.get("edits", [])
    if not isinstance(edits, list):
        return []
    # Several edits often target the same file (e.g. a rename touching an import and a
    # call). Apply them in order on top of each other and return one entry per file —
    # materializing each against the original made later edits silently undo earlier ones.
    parsed: dict[str, dict[str, str]] = {}
    for edit in edits:
        if not isinstance(edit, dict):
            continue
        path = str(edit.get("path", ""))
        summary = str(edit.get("summary", "Suggested edit"))
        if not path:
            continue
        try:
            safe_path = _safe_path(root, path)
        except ValueError:
            continue
        if not safe_path.exists() or not safe_path.is_file() or not _is_text_file(safe_path):
            continue
        rel = relative(safe_path, root)
        previous = parsed.get(rel)
        original = previous["original"] if previous else read_text_safely(safe_path, max_chars=200_000)
        current = previous["content"] if previous else original
        content = _materialize_edit_content(current, edit)
        if content is None or _looks_like_truncated_replacement(current, content):
            continue
        if previous:
            previous["content"] = content
            previous["summary"] = f"{previous['summary']}; {summary}"
            previous.pop("find", None)  # a merged entry is applied by content
            previous.pop("replace", None)
            continue
        entry = {"path": rel, "summary": summary, "content": content, "original": original}
        raw_find = edit.get("find")
        raw_replace = edit.get("replace")
        if isinstance(raw_find, str) and isinstance(raw_replace, str) and raw_find:
            entry["find"] = raw_find
            entry["replace"] = raw_replace
        parsed[rel] = entry
    return list(parsed.values())


def parse_edit_status(raw: str) -> tuple[str, list[str]]:
    text = raw.strip()
    match = re.search(r"(?s)```(?:json)?\s*(\{.*\})\s*```", text)
    if match:
        text = match.group(1)
    elif "{" in text and "}" in text:
        text = text[text.find("{") : text.rfind("}") + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return "unable", []
    if not isinstance(data, dict):
        return "unable", []
    status = str(data.get("status", "")).strip().lower()
    notes_raw = data.get("notes", [])
    notes = [str(item) for item in notes_raw if isinstance(item, str)] if isinstance(notes_raw, list) else []
    return status, notes


def _materialize_edit_content(original: str, edit: dict[str, Any]) -> str | None:
    content = edit.get("content")
    if isinstance(content, str):
        return content

    find = edit.get("find")
    replace = edit.get("replace")
    if isinstance(find, str) and isinstance(replace, str) and find:
        if find not in original:
            return None
        return original.replace(find, replace, 1)
    return None


def _looks_like_truncated_replacement(original: str, replacement: str) -> bool:
    if len(original) < 400:
        return False
    if len(replacement) >= len(original) * 0.5:
        return False
    original_lines = {line.strip() for line in original.splitlines() if line.strip()}
    replacement_lines = {line.strip() for line in replacement.splitlines() if line.strip()}
    if not replacement_lines:
        return True
    overlap = len(original_lines & replacement_lines)
    return overlap < max(3, len(replacement_lines) // 2)


def run_diagnostics(root: Path) -> dict[str, str]:
    settings = resolve_settings(root)
    report = SelfDiagnosticEngine(root, settings).run(check_model=False)
    return {"markdown": report.to_markdown()}


def run_diagnostics_with_settings(root: Path, settings_root: Path) -> dict[str, str]:
    settings = resolve_settings(settings_root)
    report = SelfDiagnosticEngine(root, settings).run(check_model=False)
    return {"markdown": report.to_markdown()}


SERVICE_MARKERS = {
    "pyproject.toml",
    "requirements.txt",
    "package.json",
    "Dockerfile",
    "docker-compose.yml",
    "compose.yml",
    "app.py",
    "main.py",
}


def collect_cloud_native_inventory(root: Path) -> dict[str, Any]:
    services: list[dict[str, Any]] = []
    model_names: dict[str, list[str]] = {}
    dependency_names: dict[str, list[str]] = {}
    cache_hits: list[dict[str, str]] = []
    gateway_hits: list[dict[str, str]] = []

    for folder in sorted((path for path in root.iterdir() if path.is_dir()), key=lambda item: item.name.lower()):
        if folder.name in SKIP_DIRS or folder.name.startswith("."):
            continue
        manifests = [marker for marker in SERVICE_MARKERS if (folder / marker).exists()]
        text_files = [path for path in _iter_service_files(folder)[:80]]
        dependencies = _collect_dependencies(folder)
        models = _collect_model_names(text_files)
        caches = _collect_keyword_hits(text_files, {"cache", "redis", "memcached", "ttl"})
        gateways = _collect_keyword_hits(text_files, {"gateway", "router", "nginx", "traefik", "ingress", "cors"})

        if manifests or dependencies or models or caches or gateways or text_files:
            service = {
                "name": folder.name,
                "path": relative(folder, root),
                "manifests": manifests,
                "dependencies": dependencies,
                "models": models,
                "cacheSignals": caches[:8],
                "gatewaySignals": gateways[:8],
            }
            services.append(service)

            for dependency in dependencies:
                dependency_names.setdefault(dependency, []).append(folder.name)
            for model in models:
                model_names.setdefault(model, []).append(folder.name)
            cache_hits.extend({"service": folder.name, **hit} for hit in caches[:8])
            gateway_hits.extend({"service": folder.name, **hit} for hit in gateways[:8])

    return {
        "workspace": str(root),
        "services": services,
        "sharedDependencies": {
            name: sorted(set(service_names))
            for name, service_names in sorted(dependency_names.items())
            if len(set(service_names)) > 1
        },
        "duplicateModels": {
            name: sorted(set(service_names))
            for name, service_names in sorted(model_names.items())
            if len(set(service_names)) > 1
        },
        "cacheSignals": cache_hits[:40],
        "gatewaySignals": gateway_hits[:40],
    }


def build_cloud_native_audit_prompt(root: Path) -> str:
    inventory = collect_cloud_native_inventory(root)
    return f"""You are Buildly Code auditing a multi-repo or cloud-native workspace.

Treat each top-level folder as a potential microservice. Use the inventory below to produce a concise architecture audit with these sections:

- Service map
- Library and dependency mapping
- Model duplication and consolidation risks
- All-repo model ERD, inferred from discovered model names
- Gateway, routing, and cache efficiency review
- Suggested target architecture
- Highest-priority next checks

Be specific about service names and files where signals exist. If evidence is incomplete, say what to inspect next.

Inventory JSON:
{json.dumps(inventory, indent=2)}
"""


def run_cloud_native_audit(root: Path, settings_root: Path | None = None) -> dict[str, Any]:
    inventory = collect_cloud_native_inventory(root)
    settings = resolve_settings(settings_root or root)
    client = model_client(settings)
    try:
        report = normalize_chat_response(client.generate(build_cloud_native_audit_prompt(root)))
        status = "pass"
    except ModelError as exc:
        report = f"Model error: {exc}\n\nLocal inventory was still collected for review."
        status = "model-error"
    return {"status": status, "report": report, "inventory": inventory}


DATABASE_KEYWORDS = {
    "postgres": {"postgres", "postgresql", "psycopg", "asyncpg", "pgvector"},
    "mysql": {"mysql", "pymysql", "mysqlclient", "mariadb"},
    "sqlite": {"sqlite", "sqlite3"},
    "mongodb": {"mongodb", "mongo", "pymongo", "motor"},
    "redis": {"redis", "django-redis", "cacheops"},
    "memcached": {"memcached", "pymemcache"},
    "elasticsearch": {"elasticsearch", "opensearch"},
    "kafka": {"kafka", "confluent"},
    "rabbitmq": {"rabbitmq", "amqp", "pika"},
    "celery": {"celery"},
}


def collect_database_and_model_inventory(root: Path) -> dict[str, Any]:
    services: list[dict[str, Any]] = []
    all_models: dict[str, list[str]] = {}
    all_databases: dict[str, list[str]] = {}

    for folder in sorted((path for path in root.iterdir() if path.is_dir()), key=lambda item: item.name.lower()):
        if folder.name in SKIP_DIRS or folder.name.startswith("."):
            continue
        text_files = _iter_service_files(folder)[:120]
        dependencies = _collect_dependencies(folder)
        dependency_text = " ".join(dependencies).lower()
        database_signals: dict[str, list[dict[str, str]]] = {}
        for database, keywords in DATABASE_KEYWORDS.items():
            hits = _collect_keyword_hits(text_files, keywords)
            if any(keyword in dependency_text for keyword in keywords) or hits:
                database_signals[database] = hits[:6]
                all_databases.setdefault(database, []).append(folder.name)

        models = _collect_model_names(text_files)
        for model in models:
            all_models.setdefault(model, []).append(folder.name)

        if models or database_signals:
            services.append(
                {
                    "name": folder.name,
                    "path": relative(folder, root),
                    "models": models,
                    "databases": sorted(database_signals),
                    "databaseSignals": database_signals,
                }
            )

    return {
        "services": services,
        "databases": {name: sorted(set(names)) for name, names in sorted(all_databases.items())},
        "duplicateModels": {
            name: sorted(set(names)) for name, names in sorted(all_models.items()) if len(set(names)) > 1
        },
        "models": {name: sorted(set(names)) for name, names in sorted(all_models.items())},
    }


def generate_platform_report(
    root: Path,
    settings_root: Path | None = None,
    *,
    include_ai: bool = True,
) -> dict[str, Any]:
    inventory = collect_cloud_native_inventory(root)
    database_inventory = collect_database_and_model_inventory(root)
    kubernetes = kubectl_diagnostics(root)
    github_actions = kubernetes.get("githubActions") or scan_github_actions_deployments(root)
    findings = analyze_platform_findings(inventory, database_inventory, kubernetes, github_actions)
    ai_report = ""
    status = "pass"
    if include_ai:
        try:
            settings = resolve_settings(settings_root or root)
            ai_report = normalize_chat_response(
                model_client(settings).generate(
                    build_platform_report_prompt(root, inventory, database_inventory, kubernetes, findings)
                )
            )
        except ModelError as exc:
            ai_report = f"Model enhancement unavailable: {exc}"
            status = "model-error"

    reports = render_platform_reports(
        root=root,
        inventory=inventory,
        database_inventory=database_inventory,
        kubernetes=kubernetes,
        github_actions=github_actions,
        findings=findings,
        ai_report=ai_report,
    )
    report_dir = root / BB_DIR / REPORTS_DIR
    report_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict[str, str]] = []
    for filename, content in reports.items():
        path = report_dir / filename
        path.write_text(content, encoding="utf-8")
        written.append({"name": filename, "path": relative(path, root), "content": content})

    return {
        "status": status,
        "summary": {
            "services": len(inventory.get("services", [])),
            "databases": len(database_inventory.get("databases", {})),
            "kubernetesWorkloads": len(kubernetes.get("workloads", [])),
            "kubernetesPods": len(kubernetes.get("pods", [])),
            "findings": len(findings.get("performance", []))
            + len(findings.get("refactor", []))
            + len(findings.get("bugs", [])),
        },
        "reports": written,
        "findings": findings,
    }


def build_platform_report_prompt(
    root: Path,
    inventory: dict[str, Any],
    database_inventory: dict[str, Any],
    kubernetes: dict[str, Any],
    findings: dict[str, list[dict[str, str]]],
) -> str:
    payload = {
        "workspace": str(root),
        "serviceInventory": inventory,
        "databaseAndModelInventory": database_inventory,
        "kubernetes": {
            "tools": kubernetes.get("tools", {}),
            "currentContext": kubernetes.get("currentContext", ""),
            "contexts": kubernetes.get("contexts", []),
            "namespaces": kubernetes.get("namespaces", []),
            "workloads": kubernetes.get("workloads", [])[:120],
            "pods": kubernetes.get("pods", [])[:120],
            "services": kubernetes.get("services", [])[:120],
            "repoMatches": kubernetes.get("repoMatches", [])[:120],
            "notes": kubernetes.get("notes", []),
        },
        "localFindings": findings,
    }
    return f"""You are Buildly Code writing a platform diagnostic and refactor report.

Use the evidence below to produce concise, evidence-backed recommendations for a single app or microservice platform.
Cover performance, database/model design, gateway/cache efficiency, Kubernetes deployment health, bug risks, and refactor opportunities.
Do not invent resources that are not present. If kubectl data is missing, say exactly what is missing.
Write the report directly. Do not ask follow-up questions.

Evidence JSON:
{json.dumps(payload, indent=2)}
"""


def analyze_platform_findings(
    inventory: dict[str, Any],
    database_inventory: dict[str, Any],
    kubernetes: dict[str, Any],
    github_actions: list[dict[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    findings: dict[str, list[dict[str, str]]] = {"performance": [], "refactor": [], "bugs": []}
    for pod in kubernetes.get("pods", []):
        restarts = int(pod.get("restarts", 0) or 0)
        phase = str(pod.get("phase", ""))
        name = f"{pod.get('namespace')}/{pod.get('name')}"
        if restarts:
            findings["performance"].append(
                {"title": "Pod restarts detected", "detail": f"{name} has {restarts} restart(s)."}
            )
        if phase and phase != "Running":
            findings["bugs"].append({"title": "Pod is not running", "detail": f"{name} is in phase {phase}."})

    for workload in kubernetes.get("workloads", []):
        replicas = int(workload.get("replicas", 0) or 0)
        available = int(workload.get("available", 0) or 0)
        if replicas > available:
            findings["bugs"].append(
                {
                    "title": "Deployment availability gap",
                    "detail": f"{workload.get('namespace')}/{workload.get('name')} has {available}/{replicas} replicas available.",
                }
            )

    for service in kubernetes.get("services", []):
        if not service.get("selector") and service.get("type") != "ExternalName":
            findings["bugs"].append(
                {
                    "title": "Service has no selector",
                    "detail": f"{service.get('namespace')}/{service.get('name')} may not route to pods.",
                }
            )

    for model, services in inventory.get("duplicateModels", {}).items():
        findings["refactor"].append(
            {"title": "Duplicate model name", "detail": f"{model} appears in {', '.join(services)}."}
        )
    for model, services in database_inventory.get("duplicateModels", {}).items():
        detail = f"{model} appears in {', '.join(services)}."
        if not any(item["detail"] == detail for item in findings["refactor"]):
            findings["refactor"].append({"title": "Duplicate data model", "detail": detail})

    for service in inventory.get("services", []):
        manifests = set(service.get("manifests", []))
        if service.get("dependencies") and "Dockerfile" not in manifests:
            findings["refactor"].append(
                {
                    "title": "Service lacks Dockerfile marker",
                    "detail": f"{service.get('name')} has dependencies but no Dockerfile was found at the service root.",
                }
            )
        if service.get("gatewaySignals") and not service.get("cacheSignals"):
            findings["performance"].append(
                {
                    "title": "Gateway path without cache signal",
                    "detail": f"{service.get('name')} has gateway/routing signals but no cache signal in the scanned files.",
                }
            )

    if kubernetes.get("tools", {}).get("kubectl") == "not found":
        findings["bugs"].append({"title": "kubectl unavailable", "detail": "Install kubectl or add it to PATH for live cluster diagnostics."})
    elif not kubernetes.get("currentContext"):
        findings["bugs"].append({"title": "No Kubernetes context", "detail": "kubectl did not report a current context."})

    if not github_actions:
        findings["refactor"].append(
            {
                "title": "No deployment workflow signals",
                "detail": "No GitHub Actions workflows with kubectl, gcloud, helm, Docker, GKE, or Cloud Run signals were found.",
            }
        )
    if not database_inventory.get("services"):
        findings["refactor"].append(
            {"title": "No database/model map found", "detail": "No database or model signals were discovered in top-level services."}
        )
    return findings


def render_platform_reports(
    *,
    root: Path,
    inventory: dict[str, Any],
    database_inventory: dict[str, Any],
    kubernetes: dict[str, Any],
    github_actions: list[dict[str, Any]],
    findings: dict[str, list[dict[str, str]]],
    ai_report: str,
) -> dict[str, str]:
    generated = datetime.now().isoformat(timespec="seconds")
    diagnostic = "\n".join(
        [
            "# Platform Diagnostic Report",
            "",
            f"Generated: {generated}",
            f"Workspace: `{root}`",
            "",
            "## Summary",
            f"- Services scanned: {len(inventory.get('services', []))}",
            f"- Databases detected: {len(database_inventory.get('databases', {}))}",
            f"- Kubernetes context: {kubernetes.get('currentContext') or 'none'}",
            f"- Workloads: {len(kubernetes.get('workloads', []))}",
            f"- Pods: {len(kubernetes.get('pods', []))}",
            f"- Services: {len(kubernetes.get('services', []))}",
            f"- GitHub deployment workflows: {len(github_actions)}",
            "",
            "## Service Map",
            *_service_lines(inventory),
            "",
            "## Kubernetes",
            *_kubernetes_lines(kubernetes),
            "",
            "## Databases And Models",
            *_database_lines(database_inventory),
            "",
            "## Deployment Automation",
            *_github_action_lines(github_actions),
            "",
            "## AI Review",
            ai_report or "AI review was not requested or no configured model was available.",
        ]
    )
    refactor = "\n".join(
        [
            "# Suggested Refactor Report",
            "",
            f"Generated: {generated}",
            "",
            "## Refactor Opportunities",
            *_finding_lines(findings.get("refactor", [])),
            "",
            "## Performance Opportunities",
            *_finding_lines(findings.get("performance", [])),
            "",
            "## Dependency Map",
            *_mapping_lines(inventory.get("sharedDependencies", {}), empty="No shared dependencies were detected."),
            "",
            "## Duplicate Models",
            *_mapping_lines(
                {**inventory.get("duplicateModels", {}), **database_inventory.get("duplicateModels", {})},
                empty="No duplicate model names were detected.",
            ),
        ]
    )
    bugs = "\n".join(
        [
            "# Bug Risk Report",
            "",
            f"Generated: {generated}",
            "",
            "## Bug Risks",
            *_finding_lines(findings.get("bugs", [])),
            "",
            "## Cluster Notes",
            *_plain_lines(kubernetes.get("notes", []), empty="No cluster diagnostic notes."),
        ]
    )
    return {
        "platform-diagnostic.md": diagnostic + "\n",
        "suggested-refactor-report.md": refactor + "\n",
        "bug-risk-report.md": bugs + "\n",
    }


def _service_lines(inventory: dict[str, Any]) -> list[str]:
    services = inventory.get("services", [])
    if not services:
        return ["No services were discovered."]
    return [
        f"- `{service.get('path')}`: manifests={', '.join(service.get('manifests', [])) or 'none'}; "
        f"dependencies={len(service.get('dependencies', []))}; models={', '.join(service.get('models', [])) or 'none'}"
        for service in services
    ]


def _kubernetes_lines(kubernetes: dict[str, Any]) -> list[str]:
    lines = [
        f"- kubectl: {kubernetes.get('tools', {}).get('kubectl', 'not found')}",
        f"- gcloud: {kubernetes.get('tools', {}).get('gcloud', 'not found')}",
        f"- current context: {kubernetes.get('currentContext') or 'none'}",
    ]
    lines.extend(
        f"- deployment `{item.get('namespace')}/{item.get('name')}`: {item.get('available')}/{item.get('replicas')} available; images={', '.join(item.get('images', [])) or 'none'}"
        for item in kubernetes.get("workloads", [])[:80]
    )
    lines.extend(
        f"- pod `{item.get('namespace')}/{item.get('name')}`: phase={item.get('phase')}; restarts={item.get('restarts')}"
        for item in kubernetes.get("pods", [])[:80]
    )
    return lines


def _database_lines(database_inventory: dict[str, Any]) -> list[str]:
    lines = ["### Databases", *_mapping_lines(database_inventory.get("databases", {}), empty="No database signals found.")]
    lines.extend(["", "### Models"])
    lines.extend(_mapping_lines(database_inventory.get("models", {}), empty="No model signals found."))
    return lines


def _github_action_lines(workflows: list[dict[str, Any]]) -> list[str]:
    if not workflows:
        return ["No GitHub Actions deployment signals found."]
    return [f"- `{workflow.get('path')}`: {', '.join(workflow.get('signals', []))}" for workflow in workflows]


def _mapping_lines(mapping: dict[str, list[str]], *, empty: str) -> list[str]:
    if not mapping:
        return [empty]
    return [f"- `{name}`: {', '.join(values)}" for name, values in sorted(mapping.items())]


def _finding_lines(findings: list[dict[str, str]]) -> list[str]:
    if not findings:
        return ["No findings in this category."]
    return [f"- **{item.get('title', 'Finding')}**: {item.get('detail', '')}" for item in findings]


def _plain_lines(items: list[str], *, empty: str) -> list[str]:
    if not items:
        return [empty]
    return [f"- {item}" for item in items]


def _iter_service_files(folder: Path) -> list[Path]:
    paths: list[Path] = []
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(folder).parts):
            continue
        if _is_text_file(path):
            paths.append(path)
    return sorted(paths)


def _collect_dependencies(folder: Path) -> list[str]:
    dependencies: set[str] = set()
    requirements = folder / "requirements.txt"
    if requirements.exists():
        for line in read_text_safely(requirements, max_chars=20_000).splitlines():
            name = re.split(r"[<>=~!;\s]", line.strip(), maxsplit=1)[0]
            if name and not name.startswith("#"):
                dependencies.add(name)

    package_json = folder / "package.json"
    if package_json.exists():
        try:
            data = json.loads(read_text_safely(package_json, max_chars=80_000))
        except json.JSONDecodeError:
            data = {}
        for section in ("dependencies", "devDependencies"):
            values = data.get(section, {})
            if isinstance(values, dict):
                dependencies.update(str(name) for name in values)

    pyproject = folder / "pyproject.toml"
    if pyproject.exists():
        try:
            data = tomllib.loads(read_text_safely(pyproject, max_chars=80_000))
        except tomllib.TOMLDecodeError:
            data = {}
        project = data.get("project", {}) if isinstance(data, dict) else {}
        if isinstance(project, dict):
            for dependency in project.get("dependencies", []):
                if isinstance(dependency, str):
                    name = re.split(r"[<>=~!;\s\[]", dependency.strip(), maxsplit=1)[0]
                    if name:
                        dependencies.add(name)
            optional = project.get("optional-dependencies", {})
            if isinstance(optional, dict):
                for values in optional.values():
                    if isinstance(values, list):
                        for dependency in values:
                            if isinstance(dependency, str):
                                name = re.split(r"[<>=~!;\s\[]", dependency.strip(), maxsplit=1)[0]
                                if name:
                                    dependencies.add(name)
    return sorted(dependencies)


def _collect_model_names(paths: list[Path]) -> list[str]:
    models: set[str] = set()
    model_base_names = {"BaseModel", "SQLModel", "Model", "DeclarativeBase"}
    for path in paths:
        if _language(path) != "python":
            continue
        try:
            tree = ast.parse(read_text_safely(path, max_chars=120_000), filename=str(path))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            base_names = {_ast_name(base) for base in node.bases}
            if model_base_names & base_names or node.name.endswith(("Model", "Schema", "Entity")):
                models.add(node.name)
    return sorted(models)


def _ast_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _ast_name(node.value)
    return ""


def _collect_keyword_hits(paths: list[Path], keywords: set[str]) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    for path in paths:
        content = read_text_safely(path, max_chars=80_000)
        for index, line in enumerate(content.splitlines(), start=1):
            lowered = line.lower()
            if any(keyword in lowered for keyword in keywords):
                hits.append({"path": path.name, "line": str(index), "text": line.strip()[:180]})
                break
        if len(hits) >= 20:
            break
    return hits


_extra_windows: dict[int, tuple[WorkspaceSession, ThreadingHTTPServer]] = {}
_window_lock = threading.Lock()


def open_project_window(root: Path) -> None:
    """One independent loopback workspace per project for this backend lifetime."""
    if getattr(sys, "frozen", False) and sys.platform=="darwin":
        app = next(parent for parent in Path(sys.executable).resolve().parents if parent.suffix==".app")
        subprocess.run(["/usr/bin/open","-n",str(app),"--args","--workspace",str(root)],check=True)
        return
    with _window_lock:
        existing = next((server for child,server in _extra_windows.values() if child.root==root),None)
        if existing is None:
            if len(_extra_windows) >= 10:
                raise ValueError("Close and restart bcode before opening more windows")
            child = WorkspaceSession(root)
            child._root = child._base_root = root
            server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(child))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            _extra_windows[server.server_port] = child, server
            existing = server
        port = existing.server_port
    webbrowser.open_new(f"http://127.0.0.1:{port}/")


def _make_handler(session: WorkspaceSession) -> type[BaseHTTPRequestHandler]:
    from .staged_ui import StagedPanel
    staged_panel = StagedPanel()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            try:
                root = session.root
                if parsed.path == "/":
                    self._send_html(APP_HTML.replace("__BB_CODE_SESSION_TOKEN__", session.token))
                elif parsed.path == "/manifest.json":
                    self._send_static_file("manifest.json", "application/manifest+json")
                elif parsed.path == "/service-worker.js":
                    self._send_static_file("service-worker.js", "application/javascript; charset=utf-8")
                elif parsed.path in {"/icon.png", "/apple-touch-icon.png", "/favicon.ico"}:
                    self._send_logo_file()
                elif parsed.path.startswith("/static/"):
                    asset = _safe_path(STATIC_DIR, parsed.path.removeprefix("/static/"))
                    self._send_static_file(str(asset.relative_to(STATIC_DIR)), mimetypes.guess_type(asset)[0] or "application/octet-stream")
                elif parsed.path == "/api/project-library":
                    self._send_json(project_library.read())
                elif parsed.path == "/api/labs/config":
                    self._send_json(labs.config(root))
                elif parsed.path == "/api/mcp/connections":
                    self._send_json(mcp_connections.catalog(root))
                elif parsed.path == "/api/providers":
                    self._send_json(providers.hub_status(resolve_settings(session.settings_root)))
                elif parsed.path == "/api/usage":
                    query = parse_qs(parsed.query)
                    self._send_json(usage.summary(str(root) if query.get("scope", [""])[0] == "workspace" else "", query.get("since", [""])[0]))
                elif parsed.path == "/api/ide/tree":
                    query = parse_qs(parsed.query)
                    self._send_json(ide_workspace.directory_entries(root, query.get("path", [""])[0], int(query.get("offset", ["0"])[0])))
                elif parsed.path == "/api/ide/files":
                    self._send_json(ide_workspace.file_index(root, parse_qs(parsed.query).get("q", [""])[0]))
                elif parsed.path == "/api/ide/file":
                    self._send_json(ide_workspace.editor_file(root, parse_qs(parsed.query).get("path", [""])[0]))
                elif parsed.path == "/api/ide/changes":
                    self._send_json({"changes": ide_workspace.changed_files(root)})
                elif re.fullmatch(r"/run-panel/runs/[^/]+/(activity|file)", parsed.path):
                    _, run_id, action = parsed.path.rsplit("/", 2)
                    runner = get_runner(session.settings_root)
                    self._send_json(ide_workspace.agent_activity(runner, run_id) if action == "activity" else
                                    ide_workspace.agent_file(runner, run_id, parse_qs(parsed.query).get("path", [""])[0]))
                elif parsed.path == "/api/workspace":
                    self._send_json(collect_session_workspace(session))
                elif parsed.path == "/api/context":
                    self._send_json({"markdown": scan_repository(root).to_markdown()})
                elif parsed.path == "/api/diagnostics":
                    self._send_json(run_diagnostics_with_settings(root, session.settings_root))
                elif parsed.path == "/api/settings":
                    self._send_json(settings_payload(session.settings_root))
                elif parsed.path == "/api/opencode-status":
                    self._send_json(_opencode_status_payload(session.settings_root))
                elif parsed.path == "/api/file":
                    rel_path = parse_qs(parsed.query).get("path", [""])[0]
                    self._send_json(read_workspace_file(root, rel_path))
                elif parsed.path == "/api/search":
                    query = parse_qs(parsed.query).get("q", [""])[0]
                    self._send_json(search_workspace(root, query))
                elif parsed.path == "/api/git":
                    self._send_json(git_status(root))
                elif parsed.path == "/api/lint":
                    rel_path = parse_qs(parsed.query).get("path", [""])[0]
                    self._send_json(lint_workspace_file(root, rel_path))
                elif parsed.path == "/api/integrations/k8s-monitor":
                    self._send_json(k8s_monitor_integration_status())
                elif parsed.path == "/run-panel/runs":
                    self._send_json({"runs": get_runner(session.settings_root).store.list_runs()})
                elif parsed.path.startswith("/run-panel/runs/"):
                    run_id = parsed.path.removeprefix("/run-panel/runs/")
                    run = get_runner(session.settings_root).store.get_run(run_id)
                    if run is None:
                        self.send_error(HTTPStatus.NOT_FOUND)
                    else:
                        self._send_json(run)
                elif parsed.path == "/reports":
                    rel_path = parse_qs(parsed.query).get("path", [""])[0]
                    markdown = read_report_file(root, rel_path)
                    if parse_qs(parsed.query).get("raw", [""])[0] == "1":
                        self._send_markdown(markdown)
                    else:
                        self._send_html(render_report_html(rel_path, markdown))
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)
            except FileNotFoundError:
                self.send_error(HTTPStatus.NOT_FOUND)
            except ValueError:
                self.send_error(HTTPStatus.BAD_REQUEST)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not self._is_authorized_post():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            try:
                length = int(self.headers.get("content-length", "0"))
                if length > MAX_POST_BYTES:
                    self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                    return
                payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except (ValueError, json.JSONDecodeError):
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            try:
                root = session.root
                if parsed.path == "/api/projects/init":
                    if get_runner(session.settings_root).active:
                        raise ValueError("Finish or cancel the active run first.")
                    parent = Path(str(payload.get("parent", ""))).expanduser()
                    if not parent.is_absolute() or not parent.is_dir():
                        raise ValueError("Choose a project location first.")
                    name = payload.get("name")
                    if name is not None and (not isinstance(name, str) or not name.strip()
                            or name.startswith(".") or "/" in name or ":" in name):
                        raise ValueError("Enter a single new folder name.")
                    target = parent / name if name else parent
                    project_library.initialize_project(target, create=name is not None)
                    self._send_json({"path": str(target.resolve())})
                elif parsed.path == "/api/workspace":
                    if get_runner(session.settings_root).active:
                        raise ValueError("Cancel or finish the active agent run before changing projects.")
                    close_runner(session.settings_root)
                    self._send_json(session.switch(str(payload.get("path", ""))))
                elif parsed.path == "/api/repo":
                    if get_runner(session.settings_root).active:
                        raise ValueError("Cancel or finish the active agent run before changing repositories.")
                    close_runner(session.settings_root)
                    self._send_json(session.switch_repo(str(payload.get("path", ""))))
                elif parsed.path == "/api/settings":
                    self._send_json(update_settings(session.settings_root, payload))
                elif parsed.path == "/api/settings/test":
                    self._send_json(test_model_settings(session.settings_root, payload))
                elif parsed.path == "/api/settings/models":
                    self._send_json(list_model_settings(session.settings_root, payload))
                elif parsed.path == "/api/staged":
                    self._send_json(staged_panel.handle(root, payload, resolve_settings(session.settings_root)))
                elif parsed.path == "/api/chat/history":
                    if payload.get("root") != str(root):
                        raise ValueError("Project changed")
                    self._send_json({"messages":task_chats.history(root,str(payload.get("thread","")))})
                elif parsed.path == "/api/tasks":
                    self._send_json({"tasks":task_chats.request(root,payload), "projects":task_chats.projects()})
                elif parsed.path == "/api/task-window":
                    if payload.get("root") != str(root):
                        raise ValueError("Project changed")
                    destination = str(payload.get("destination",root))
                    if destination != str(root) and destination not in task_chats.projects():
                        raise ValueError("Choose an existing task project")
                    open_project_window(Path(destination))
                    self._send_json({"opened":True})
                elif parsed.path == "/api/chat":
                    if payload.get("root",str(root)) != str(root):
                        raise ValueError("Project changed")
                    key = payload.get("thread")
                    if key:
                        if payload.get("root") != str(root):
                            raise ValueError("Project changed")
                        item = task_chats.find(root,key)
                        if payload.get("mode")=="agent" and item["owner"]=="AI · Alderaan":
                            config = resolve_settings(session.settings_root).provider_config_for_mode("agent")
                            if config.provider!="ollama" or urlparse(config.base_url).hostname!="alderaan.home":
                                raise ValueError("Select Alderaan as Agent provider before sending this task")
                    result=chat_with_model(root, payload, session.settings_root)
                    if "thread" in payload:
                        task_chats.history(root,key or "",payload["message"],result.get("content","") if not key else "")
                    if key and result.get("content"):
                        for role,text in [("Human",payload["message"]),("AI",result["content"])]:
                            task_chats.tasks(root,dict(root=str(root),action="record",id=key,role=role,text=text[:64000]))
                    self._send_json(result)
                elif parsed.path == "/api/providers/key":
                    self._send_json(providers.save_credential(str(payload.get("provider", "")), str(payload.get("key", "")), bool(payload.get("remember", True))))
                elif parsed.path == "/api/providers/key/remove":
                    self._send_json(providers.delete_credential(str(payload.get("provider", ""))))
                elif parsed.path == "/api/providers/select":
                    providers.select_provider(session.settings_root, str(payload.get("provider", "")), str(payload.get("model", "")), str(payload.get("base_url", "")), int(payload['timeout_seconds']) if 'timeout_seconds' in payload else None)
                    self._send_json(providers.hub_status(resolve_settings(session.settings_root)))
                elif parsed.path == "/api/project-library":
                    self._send_json(project_library.update(payload))
                elif parsed.path == "/api/ide/organize":
                    runner = get_runner(session.settings_root)
                    with runner.lock:
                        if runner.active:
                            raise ValueError("Finish or cancel the active agent run before reorganizing folders.")
                        self._send_json(project_library.organize(root, payload))
                elif parsed.path == "/api/labs/config":
                    self._send_json(labs.save(root, payload))
                elif parsed.path == "/api/labs/oauth":
                    self._send_json(labs.oauth(root, payload))
                elif parsed.path == "/api/labs/key":
                    self._send_json(labs.key(root, payload))
                elif parsed.path == "/api/labs/compare":
                    from .work_items import compare_github
                    if not payload.get("product_id") or payload["product_id"] != labs.config(root)["product_id"]:
                        raise ValueError("Link the selected product to this folder before comparing.")
                    if payload.get("workspace") != str(root.resolve()):
                        raise ValueError("Workspace changed. Reopen ProductLabs.")
                    self._send_json(compare_github(root, payload.get("offset", 0)))
                elif parsed.path == "/api/labs/browse":
                    self._send_json(labs.browse(root, payload))
                elif parsed.path == "/api/mcp/save":
                    self._send_json(mcp_connections.save(root, payload))
                elif parsed.path == "/api/mcp/bind":
                    self._send_json(mcp_connections.bind(root, payload))
                elif parsed.path == "/api/mcp/remove":
                    self._send_json(mcp_connections.remove(root, str(payload.get('id',''))))
                elif parsed.path == "/api/mcp/key":
                    self._send_json(mcp_connections.save_key(root, payload))
                elif parsed.path == "/api/mcp/test":
                    self._send_json(mcp_connections.probe(root, str(payload.get('id',''))))
                elif parsed.path == "/api/ide/browse":
                    self._send_json(ide_workspace.browse_projects(str(payload.get("path", ""))))
                elif parsed.path == "/api/ide/save":
                    self._send_json(ide_workspace.save_editor_file(root, str(payload.get("path", "")),
                                        str(payload.get("content", "")), str(payload.get("revision", ""))))
                elif parsed.path == "/api/apply-edit":
                    self._send_json(
                        write_workspace_file(root, str(payload.get("path", "")), str(payload.get("content", "")))
                    )
                elif parsed.path == "/api/run-tests":
                    self._send_json(run_tests(root))
                elif parsed.path == "/api/cloud-audit":
                    self._send_json(run_cloud_native_audit(root, session.settings_root))
                elif parsed.path == "/api/kubectl-diagnostics":
                    self._send_json(kubectl_diagnostics(root))
                elif parsed.path == "/api/platform-report":
                    self._send_json(generate_platform_report(root, session.settings_root))
                elif parsed.path == "/api/integrations/k8s-monitor/start":
                    self._send_json(start_k8s_monitor(application_root()))
                elif parsed.path == "/api/integrations/k8s-monitor/stop":
                    self._send_json(stop_k8s_monitor())
                elif parsed.path == "/run-panel/runs":
                    run = start_agent_run(root, payload, session.settings_root)
                    self._send_json(run)
                elif parsed.path == "/run-panel/clear":
                    self._send_json({"cleared": get_runner(session.settings_root).store.clear_completed()})
                elif parsed.path.startswith("/run-panel/runs/"):
                    parts = parsed.path.removeprefix("/run-panel/runs/").split("/")
                    runner = get_runner(session.settings_root)
                    if len(parts) == 2 and parts[1] == "cancel":
                        self._send_json(runner.cancel(parts[0]))
                    elif len(parts) == 2 and parts[1] == "permission":
                        runner.reply(parts[0], str(payload.get("request_id", "")), str(payload.get("reply", "")))
                        self._send_json({"ok": True})
                    else:
                        self.send_error(HTTPStatus.NOT_FOUND)
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)
            except FileNotFoundError:
                self.send_error(HTTPStatus.NOT_FOUND)
            except KeyError:
                self.send_error(HTTPStatus.NOT_FOUND)
            except (ValueError, RuntimeError, OSError) as exc:
                body = json.dumps({"error": str(exc)}).encode()
                self.send_response(HTTPStatus.CONFLICT if isinstance(exc, ide_workspace.FileConflict) else HTTPStatus.BAD_REQUEST)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def _send_html(self, html: str) -> None:
            body = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, data: dict[str, Any]) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_markdown(self, text: str) -> None:
            body = text.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_static_file(self, filename: str, content_type: str) -> None:
            path = STATIC_DIR / filename
            if not path.exists() or not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            body = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_logo_file(self) -> None:
            if not LOGO_PATH.exists() or not LOGO_PATH.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            body = LOGO_PATH.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _is_authorized_post(self) -> bool:
            if self.headers.get("X-BB-Code-Token") != session.token:
                return False
            origin = self.headers.get("Origin")
            if not origin:
                return True
            origin_host = urlparse(origin).netloc
            request_host = self.headers.get("Host", "")
            return bool(origin_host and origin_host == request_host)

    return Handler


def read_report_file(root: Path, rel_path: str) -> str:
    path = _safe_path(root, rel_path)
    reports_root = (root / BB_DIR / REPORTS_DIR).resolve()
    if reports_root not in [path, *path.parents]:
        raise ValueError("Report path must be inside .bb/reports")
    if path.suffix.lower() != ".md":
        raise ValueError("Only Markdown reports can be opened")
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(rel_path)
    return read_text_safely(path, max_chars=1_000_000)


def render_report_html(rel_path: str, markdown: str) -> str:
    title = Path(rel_path).name or "Report"
    raw_href = html_lib.escape(f"/reports?path={_url_escape(rel_path)}&raw=1", quote=True)
    body = markdown_to_html(markdown)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html_lib.escape(title)}</title>
  <style>
    :root {{ color-scheme: dark; --bg: #1e1e1e; --panel: #252526; --line: #3c3c3c; --text: #d4d4d4; --muted: #9da3aa; --accent: #d7ba7d; }}
    body {{ margin: 0; background: var(--bg); color: var(--text); font: 14px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
    .page {{ max-width: 980px; margin: 0 auto; padding: 28px 24px 56px; }}
    .toolbar {{ display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 24px; padding-bottom: 12px; border-bottom: 1px solid var(--line); }}
    .path {{ color: var(--muted); overflow-wrap: anywhere; }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ color: white; text-decoration: underline; }}
    h1, h2, h3 {{ line-height: 1.25; margin: 24px 0 10px; color: white; }}
    h1 {{ font-size: 28px; margin-top: 0; }}
    h2 {{ font-size: 20px; border-bottom: 1px solid var(--line); padding-bottom: 4px; }}
    h3 {{ font-size: 16px; }}
    p {{ margin: 10px 0; }}
    ul {{ padding-left: 24px; }}
    li {{ margin: 4px 0; }}
    code {{ background: #2d2d30; color: #ce9178; padding: 1px 4px; border-radius: 3px; }}
    pre {{ overflow: auto; padding: 14px 16px; background: #181818; border: 1px solid var(--line); border-radius: 6px; }}
    pre code {{ background: transparent; color: #d4d4d4; padding: 0; }}
    hr {{ border: 0; border-top: 1px solid var(--line); margin: 24px 0; }}
  </style>
  <link rel="stylesheet" href="/static/ide.css">
</head>
<body>
  <main class="page">
    <div class="toolbar"><div class="path">{html_lib.escape(rel_path)}</div><a href="{raw_href}">Raw Markdown</a></div>
    {body}
  </main>
</body>
</html>
"""


def markdown_to_html(markdown: str) -> str:
    blocks: list[str] = []
    paragraph: list[str] = []
    list_items: list[str] = []
    in_code = False
    code_lines: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append(f"<p>{render_inline_markdown(' '.join(paragraph))}</p>")
            paragraph.clear()

    def flush_list() -> None:
        if list_items:
            blocks.append("<ul>" + "".join(f"<li>{item}</li>" for item in list_items) + "</ul>")
            list_items.clear()

    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                blocks.append(f"<pre><code>{html_lib.escape(chr(10).join(code_lines))}</code></pre>")
                code_lines.clear()
                in_code = False
            else:
                flush_paragraph()
                flush_list()
                in_code = True
            continue
        if in_code:
            code_lines.append(line)
            continue
        if not stripped:
            flush_paragraph()
            flush_list()
            continue
        if stripped == "---":
            flush_paragraph()
            flush_list()
            blocks.append("<hr />")
            continue
        heading = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if heading:
            flush_paragraph()
            flush_list()
            level = len(heading.group(1))
            blocks.append(f"<h{level}>{render_inline_markdown(heading.group(2))}</h{level}>")
            continue
        bullet = re.match(r"^[-*]\s+(.+)$", stripped)
        if bullet:
            flush_paragraph()
            list_items.append(render_inline_markdown(bullet.group(1)))
            continue
        paragraph.append(stripped)

    if in_code:
        blocks.append(f"<pre><code>{html_lib.escape(chr(10).join(code_lines))}</code></pre>")
    flush_paragraph()
    flush_list()
    return "\n".join(blocks)


def render_inline_markdown(text: str) -> str:
    escaped = html_lib.escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    return escaped


def _url_escape(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")


def _safe_path(root: Path, rel_path: str) -> Path:
    # Compare fully resolved paths on both sides: resolving only the file made every file
    # "escape" a workspace reached through a symlink (macOS /var → /private/var, /tmp,
    # symlinked project folders), so Agent mode silently saw no files at all.
    real_root = root.resolve()
    path = (real_root / rel_path).resolve()
    if real_root not in [path, *path.parents]:
        raise ValueError("Path escapes workspace")
    return path


def _is_loopback_host(host: str) -> bool:
    return host in {"localhost", "127.0.0.1", "::1"}


def _is_text_file(path: Path) -> bool:
    return path.suffix.lower() in TEXT_SUFFIXES or path.name in {"Dockerfile", "docker-compose.yml"}


def _iter_text_files(root: Path) -> list[Path]:
    paths: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if _is_text_file(path):
            paths.append(path)
    return sorted(paths)


def _language(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".py": "python",
        ".md": "markdown",
        ".toml": "toml",
        ".json": "json",
        ".yml": "yaml",
        ".yaml": "yaml",
        ".js": "javascript",
        ".jsx": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".css": "css",
        ".html": "html",
        ".sh": "bash",
    }.get(suffix, "text")


APP_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Buildly Code / Workspace</title>
    <link rel="manifest" href="/manifest.json">
    <link rel="icon" href="/icon.png" type="image/png">
    <link rel="apple-touch-icon" href="/apple-touch-icon.png">
    <meta name="theme-color" content="#1e1e1e">
  <style>
    :root {
      color-scheme: dark;
      --bg: #1e1e1e;
      --panel: #252526;
      --panel-2: #2d2d30;
      --line: #3c3c3c;
      --text: #d4d4d4;
      --muted: #9da3aa;
      --blue: #007acc;
      --green: #89d185;
      --yellow: #cca700;
      --red: #f48771;
    }
    * { box-sizing: border-box; }
    html, body { height: 100%; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font: 13px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      overflow: hidden;
    }
    .shell { display: grid; grid-template-rows: 32px minmax(0, 1fr) 22px; height: 100vh; min-height: 0; overflow: hidden; }
    .titlebar {
      display: flex; align-items: center; gap: 12px; padding: 0 10px;
      background: #323233; border-bottom: 1px solid #191919; color: #c8c8c8;
    }
    .titlebar strong { color: white; font-weight: 600; }
    .workspace-form { display: flex; align-items: center; gap: 6px; flex: 1; min-width: 0; }
    .workspace-form input {
      width: 100%; min-width: 180px; background: #1b1b1b; color: var(--text); border: 1px solid #4a4a4a;
      border-radius: 3px; padding: 4px 7px; font: inherit;
    }
    .workspace-form button {
      flex: 0 0 auto; background: #3a3d41; color: #ddd; border: 0; border-radius: 3px; padding: 5px 9px; cursor: pointer;
    }
    .workspace-form button:hover { background: #4a4d51; color: white; }
    .main {
      position: relative; display: grid; grid-template-columns: 48px minmax(220px, 280px) minmax(0, 1fr);
      padding-right: 390px; min-height: 0; height: 100%; overflow: hidden;
    }
    .activity { background: #333333; border-right: 1px solid #1b1b1b; display: flex; flex-direction: column; align-items: center; padding-top: 8px; gap: 8px; }
    .icon { width: 34px; height: 34px; border: 0; color: #ccc; background: transparent; border-radius: 4px; font-size: 17px; cursor: pointer; }
    .icon.active, .icon:hover { background: #424242; color: white; }
    .sidebar { background: var(--panel); border-right: 1px solid var(--line); min-width: 0; min-height: 0; overflow: hidden; display: grid; grid-template-rows: auto auto minmax(0, 1fr); }
    .side-head { padding: 10px 12px 8px; text-transform: uppercase; font-size: 11px; color: #bbbbbb; letter-spacing: .4px; }
    .repo-list { border-bottom: 1px solid var(--line); padding: 0 8px 8px; color: var(--muted); }
    .repo-button {
      width: 100%; text-align: left; background: transparent; color: #cccccc; border: 0; border-radius: 3px;
      padding: 4px 6px; cursor: pointer; font: inherit;
    }
    .repo-button:hover, .repo-button.active { background: #37373d; color: white; }
    .tree { min-height: 0; overflow: auto; overscroll-behavior: contain; padding: 4px 4px 20px; }
    .side-tool { padding: 8px; border-bottom: 1px solid var(--line); display: grid; gap: 8px; }
    .side-tool input {
      width: 100%; background: #1b1b1b; color: var(--text); border: 1px solid var(--line);
      border-radius: 3px; padding: 7px 8px; font: inherit;
    }
    .side-tool select {
      width: 100%; background: #1b1b1b; color: var(--text); border: 1px solid var(--line);
      border-radius: 3px; padding: 7px 8px; font: inherit;
    }
    .side-tool label { display: grid; gap: 4px; color: var(--muted); }
    .settings-status { color: var(--muted); white-space: pre-wrap; }
    .result { padding: 6px 8px; border-bottom: 1px solid #303030; cursor: pointer; }
    .result:hover { background: #37373d; }
    .result .path { color: #d7ba7d; }
    .result .line { color: var(--muted); font-size: 12px; }
    .report-links { display: grid; gap: 6px; padding: 8px; }
    .report-links a { color: #d7ba7d; text-decoration: none; }
    .report-links a:hover { color: white; text-decoration: underline; }
    .node { padding: 3px 8px; border-radius: 3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: pointer; }
    .node:hover { background: #37373d; }
    .node.file { color: #cccccc; }
    .node.dir { color: #e7e7e7; font-weight: 500; }
    .editor { min-width: 0; min-height: 0; height: 100%; overflow: hidden; display: grid; grid-template-rows: 35px minmax(0, 1fr) 180px; }
    .tabs { display: flex; align-items: end; background: var(--panel-2); border-bottom: 1px solid var(--line); overflow: hidden; }
    .tab { padding: 9px 12px; background: var(--bg); border-right: 1px solid var(--line); max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    pre {
      margin: 0; padding: 14px 16px; overflow: auto; background: #1e1e1e; color: #dcdcaa;
      font: 12.5px/1.55 "SFMono-Regular", Consolas, Menlo, monospace;
    }
    #editor { min-height: 0; max-width: 100%; white-space: pre; tab-size: 4; }
    .tok-key { color: #569cd6; }
    .tok-str { color: #ce9178; }
    .tok-com { color: #6a9955; }
    .tok-num { color: #b5cea8; }
    .tok-fn { color: #dcdcaa; }
    .tok-op { color: #d4d4d4; }
    .bottom { border-top: 1px solid var(--line); background: #181818; display: grid; grid-template-rows: 32px 1fr; min-height: 0; }
    .panel-tabs { display: flex; border-bottom: 1px solid var(--line); }
    .panel-tabs button { background: transparent; color: var(--muted); border: 0; padding: 7px 12px; cursor: pointer; }
    .panel-tabs button.active { color: white; border-bottom: 1px solid var(--blue); }
    .panel-body { overflow: auto; padding: 10px 12px; white-space: pre-wrap; color: #cfcfcf; }
    .chat {
      position: absolute; top: 0; right: 0; bottom: 0; width: 390px; z-index: 2;
      background: var(--panel); border-left: 1px solid var(--line); display: grid;
      grid-template-rows: auto auto minmax(0, 1fr); min-width: 0; min-height: 0; overflow: hidden; padding-bottom: 142px;
    }
    .chat-head { padding: 10px 12px; border-bottom: 1px solid var(--line); display: flex; justify-content: space-between; align-items: center; }
    .modebar { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; padding: 8px; border-bottom: 1px solid var(--line); }
    .modebar button, .send, .small {
      background: #0e639c; color: white; border: 0; border-radius: 3px; padding: 7px 9px; cursor: pointer;
    }
    .modebar button { background: #3a3d41; color: #ddd; }
    .modebar button.active { background: var(--blue); color: white; }
    .messages { overflow-y: auto; min-height: 0; max-height: 100%; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
    .msg { border: 1px solid var(--line); border-radius: 6px; padding: 9px 10px; white-space: pre-wrap; }
    .user { background: #12324a; }
    .assistant { background: #262626; white-space: normal; }
    .assistant h3,.assistant h4,.assistant h5 { margin: 10px 0 4px; color: #e0e0e0; font-weight: 600; }
    .assistant h3 { font-size: 14px; }
    .assistant h4 { font-size: 13px; }
    .assistant h5 { font-size: 12px; color: var(--muted); }
    .assistant p { margin: 4px 0; line-height: 1.55; }
    .assistant ul,.assistant ol { margin: 4px 0 4px 18px; padding: 0; line-height: 1.55; }
    .assistant li { margin: 2px 0; }
    .assistant code { background: #1a1a1a; border: 1px solid #3c3c3c; border-radius: 3px; padding: 1px 4px; font: 12px/1.4 "SFMono-Regular",Consolas,Menlo,monospace; color: #ce9178; }
    .assistant pre { background: #1a1a1a; border: 1px solid #3c3c3c; border-radius: 4px; padding: 10px 12px; overflow-x: auto; margin: 6px 0; }
    .assistant pre code { background: none; border: none; padding: 0; color: #d4d4d4; font-size: 12px; }
    .assistant hr { border: none; border-top: 1px solid var(--line); margin: 8px 0; }
    .assistant strong { color: #e8e8e8; font-weight: 600; }
    .assistant em { color: #c8c8c8; }
    .loading { display: inline-flex; align-items: center; gap: 8px; color: var(--muted); }
    .spinner { width: 12px; height: 12px; border: 2px solid #555; border-top-color: var(--blue); border-radius: 50%; animation: spin .8s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }
    .edit-card { border: 1px solid #4a4a4a; border-radius: 6px; padding: 8px; background: #1f2a30; display: grid; gap: 6px; }
    .edit-card code { color: #d7ba7d; }
    .edit-card button { flex-shrink: 0; }
    .diff-view { max-height: 280px; overflow: auto; border: 1px solid var(--line); border-radius: 3px; margin: 2px 0; background: #181818; }
    .diff-line { padding: 1px 10px; white-space: pre; font: 11.5px/1.45 "SFMono-Regular", Consolas, Menlo, monospace; }
    .diff-add { background: #1a3326; color: #89d185; }
    .diff-remove { background: #3a1e1e; color: #f48771; }
    .diff-same { color: #555; }
    .diff-hunk { color: #7ab; background: #1a2530; font-size: 11px; font-style: italic; }
    .edit-status { font-size: 11px; font-weight: 600; }
    .edit-batch { display: flex; gap: 8px; align-items: center; padding: 4px 0 8px; }
    details > summary { cursor: pointer; color: var(--muted); font-size: 11px; padding: 2px 0; user-select: none; outline: none; list-style: none; }
    details > summary::before { content: "\25B8 "; }
    details[open] > summary::before { content: "\25BE "; }
    .composer { position: absolute; left: 0; right: 0; bottom: 0; height: 142px; z-index: 3; background: var(--panel); border-top: 1px solid var(--line); padding: 8px; display: grid; grid-template-rows: minmax(0, 1fr) auto; gap: 8px; min-height: 0; overflow: hidden; }
    textarea {
      width: 100%; height: 84px; min-height: 0; resize: none; border: 1px solid var(--line);
      background: #1b1b1b; color: var(--text); border-radius: 4px; padding: 8px; font: inherit;
    }
    .status { background: #007acc; color: white; padding: 2px 10px; display: flex; align-items: center; gap: 14px; }
    .agent-run { border-top: 1px solid var(--line); padding: 10px 0; overflow-wrap: anywhere; }
    .agent-run pre { white-space: pre-wrap; max-height: 260px; overflow: auto; font-size: 12px; }
    .agent-run button { margin: 4px; cursor: pointer; }
    .agent-run details { margin-top: 8px; }
    .muted { color: var(--muted); }
    @media (max-width: 980px) {
      .main { grid-template-columns: 48px minmax(180px, 240px) minmax(0, 1fr); padding-right: 340px; }
      .chat { width: 340px; }
    }
  </style>
  <link rel="stylesheet" href="/static/ide.css">
</head>
<body>
    <div class="shell">
        <div class="titlebar">
            <img class="brand-logo" src="/static/buster-logo.png" alt="Buildly Code" title="Buildly Code">
            <span id="cwdDisplay" style="color:var(--muted);font-size:12px;padding-left:10px;max-width:28vw;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">Loading...</span>
            <select id="recentWorkspaces" aria-label="Recent workspaces" style="max-width:24vw;background:#1b1b1b;color:var(--text);border:1px solid #4a4a4a;border-radius:3px;padding:4px 7px;font:inherit;">
                <option value="">Recent workspaces</option>
            </select>
            <button id="openRecentBtn" type="button" style="background:#3a3d41;color:#ddd;border:0;border-radius:3px;padding:5px 9px;cursor:pointer;">Open</button>
            <button id="openEditorBtn" type="button" style="background:#3a3d41;color:#ddd;border:0;border-radius:3px;padding:5px 9px;cursor:pointer;">Open in Editor</button>
            <button id="installBtn" type="button" style="display:none;background:#007acc;color:white;border:0;border-radius:3px;padding:5px 10px;cursor:pointer;font-size:13px;">Install App</button>
            <form id="workspaceForm" class="workspace-form">
                <input id="workspacePath" aria-label="Workspace path" placeholder="Workspace path" />
                <button type="submit">Open</button>
            </form>
        </div>
        <div id="updateBanner" class="status" style="display:none;justify-content:space-between;position:sticky;top:0;z-index:4;background:#f48771;color:#1e1e1e;">
            <span>Update available</span>
            <button id="reloadAppBtn" type="button" style="background:#1e1e1e;color:#fff;border:0;border-radius:3px;padding:4px 10px;cursor:pointer;">Reload</button>
        </div>
        <div class="main">
      <div class="activity"><button class="icon active" title="Explorer" data-view="explorer">▤</button><button class="icon" title="Search" data-view="search">⌕</button><button class="icon" title="Source" data-view="source">⑂</button><button class="icon" title="Run" data-view="run">▷</button><button class="icon" title="Settings" data-view="settings">⚙</button></div>
      <aside class="sidebar">
        <div id="sideHead" class="side-head">Explorer</div>
        <div id="sideTool" class="repo-list"><div class="muted">Repos</div><div id="repos"></div></div>
        <div id="tree" class="tree"></div>
      </aside>
      <section class="editor">
        <div class="tabs" id="editorTabs"><div id="activeTab" class="tab">Welcome</div></div>
        <div class="editor-content"><div id="breadcrumbs"><span>Open a file to begin</span><span id="editorActions"></span></div>
          <div id="editorSurface"><pre id="editor">Open a repository, then choose a file. Press ⌘P / Ctrl+P to find a file.</pre></div>
          <div id="diffSurface" hidden></div></div>
        <div class="bottom">
          <div class="panel-tabs"><button class="active" data-panel="diagnostics">Diagnostics</button><button data-panel="lint">Lint</button><button data-panel="context">Context</button><button data-panel="buildly">Buildly Way</button><button data-panel="runs">Runs</button></div>
          <div id="panelBody" class="panel-body">Loading diagnostics...</div>
        </div>
      </section>
            <aside class="chat">
                <div class="chat-head"><button id="threads" class="ide-button" style="max-width:62%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">Tasks &amp; chats ▾</button><span id="approvalBadge" class="muted">Approval required</span></div>
        <div class="modebar"><button class="active" data-mode="agent">Agent</button><button data-mode="plan">Plan</button><button data-mode="debug">Debug</button><button data-mode="hints">Hints</button></div>
        <details id="stepPanel" style="padding:6px 12px;max-height:36vh;overflow:auto"><summary id="stepHeadline">Staged task · Python</summary>
        <p>Uses committed HEAD and the project virtual environment. Enter a task in chat, then start here.</p>
        <button id="stepStart">Start staged</button> <button id="stepPause">Pause</button> <button id="stepResume">Resume</button>
        <pre id="stepLog" style="white-space:pre-wrap;overflow-wrap:anywhere"></pre></details>
        <div id="agentLiveStatus" class="agent-live-status" hidden></div>
        <div id="messages" class="messages"><div class="msg assistant">Agent runs work in an isolated checkout. Approve actions here, then review the results. Plan, Debug and Hints provide advice without executing tools.</div></div>
        <div class="composer"><textarea id="prompt" placeholder="Ask about this workspace..."></textarea><button disabled id="send" class="send">Send</button></div>
      </aside>
    </div>
    <div class="status"><span id="status">Ready</span><span>Local web UI</span><span>No silent edits</span></div>
  </div>
  <script>
        const SESSION_TOKEN = "__BB_CODE_SESSION_TOKEN__";
        const state = { root: "", baseRoot: "", activeRepo: ".", openFiles: [], activeFile: null, activeLanguage: "text", mode: "agent", panels: {}, tree: [], repos: [], lint: null, settings: null, agentRuns: [], sending: false };
    const $ = (id) => document.getElementById(id);
    const html = (value) => String(value ?? "");

    async function api(path, options) {
      const requestOptions = options ? { ...options } : {};
      const headers = new Headers(requestOptions.headers || {});
      if ((requestOptions.method || "GET").toUpperCase() !== "GET") {
        headers.set("X-BB-Code-Token", SESSION_TOKEN);
      }
      requestOptions.headers = headers;
      const res = await fetch(path, requestOptions);
      if (!res.ok) { const error = await res.json().catch(() => ({})); throw new Error(error.error || `${res.status} ${res.statusText}`); }
      return res.json();
    }

    let stepTimer;
    async function stagedAction(action) {
      const trusted = ["start","resume"].includes(action);
      if(trusted && !confirm("Run generated Python, migrations and tests with your local permissions in a separate clone? Only allow trusted projects.")) return;
      clearTimeout(stepTimer);
      try {
        const result = await api("/api/staged", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action,trusted,task:$("prompt").value})});
        $("stepHeadline").textContent = result.status ? "Staged · "+result.status+" · "+result.elapsed+"s · "+(result.step||result.model) : "Staged task · Python";
        $("stepLog").textContent = [result.task,...(result.events||[]),result.candidate].filter(Boolean).join(String.fromCharCode(10));
        $("stepStart").disabled=!!result.active;
        $("stepPause").disabled=!result.active;
        $("stepResume").disabled=!!result.active||!result.candidate||result.status==="review";
        if(result.active) stepTimer=setTimeout(()=>stagedAction("status"),2000);
      } catch(error) { $("stepLog").textContent=error.message; }
    }
    for(const action of ["Start","Pause","Resume"]) $("step"+action).onclick=()=>stagedAction(action.toLowerCase());
    $("stepPanel").ontoggle=()=>stagedAction("status");

    function renderTree(nodes, depth = 0) {
      return nodes.map(node => {
        const pad = `padding-left:${8 + depth * 12}px`;
                const safeName = escapeHtml(node.name);
                const safePath = escapeHtml(node.path);
                const label = node.type === "dir" ? `${node.collapsed ? "▸" : "▾"} ${safeName}` : `  ${safeName}`;
                const row = `<div class="node ${node.type}" style="${pad}" data-path="${safePath}" data-type="${node.type}">${label}</div>`;
        return row + (node.children && !node.collapsed ? renderTree(node.children, depth + 1) : "");
      }).join("");
    }

        function workspaceRecentKey() { return "bb-code:recent-workspaces"; }

        function loadRecentWorkspaces() {
            try {
                const value = JSON.parse((window.bbPreferences || localStorage).getItem(workspaceRecentKey()) || "[]");
                return Array.isArray(value) ? value.filter(item => typeof item === "string" && item.trim()) : [];
            } catch {
                return [];
            }
        }

        function saveRecentWorkspaces(workspaces) {
            (window.bbPreferences || localStorage).setItem(workspaceRecentKey(), JSON.stringify(workspaces.slice(0, 8)));
        }

        function rememberWorkspace(path) {
            if (!path) return;
            const recent = loadRecentWorkspaces().filter(item => item !== path);
            recent.unshift(path);
            saveRecentWorkspaces(recent);
            renderRecentWorkspaces();
        }

        function renderRecentWorkspaces() {
            const select = $("recentWorkspaces");
            if (!select) return;
            if (!select) return;
            const recent = loadRecentWorkspaces();
            select.innerHTML = `<option value="">Recent workspaces</option>${recent.map(path => `<option value="${escapeHtml(path)}">${escapeHtml(path)}</option>`).join("")}`;
        }

        async function openCurrentFileInEditor() {
            if (!state.activeFile) {
                setStatus("No file open");
                return;
            }
            const absolutePath = `${state.root.replace(/\/$/, "")}/${state.activeFile}`;
            window.open(encodeURI(`vscode://file${absolutePath}`), "_blank", "noopener");
            setStatus(`Opening ${state.activeFile} in editor`);
        }

        async function loadWorkspace(data) {
            data = data || await api("/api/workspace");
            state.root = data.root;
            await window.taskMenu?.load(data.root);
            state.baseRoot = data.baseRoot || data.root;
            state.activeRepo = data.activeRepo || ".";
            state.tree = data.tree;
            state.repos = data.repos;
            state.openFiles = [];
            state.activeFile = null;
            state.activeLanguage = "text";
            state.panels = {};
            state.lint = null;
            $("workspacePath").value = data.root;
            $("cwdDisplay").textContent = data.root;
            rememberWorkspace(data.root);
            if ($("activeTab")) $("activeTab").textContent = "Welcome";
            $("editor").textContent = "// Open a file from Explorer, then ask Buildly Code for planning, debug help, or inline hints.";
            showExplorer();
            await refreshAgentRuns();
            setStatus(`Workspace ${data.name}`);
        }

        let deferredPrompt = null;
        let waitingServiceWorker = null;
        let reloadForUpdate = false;
        const installBtn = $("installBtn");
        const updateBanner = $("updateBanner");
        const reloadAppBtn = $("reloadAppBtn");
        const openEditorBtn = $("openEditorBtn");
        const recentWorkspaces = $("recentWorkspaces");
        const openRecentBtn = $("openRecentBtn");

        function showUpdateAvailable() {
            updateBanner.style.display = "flex";
        }

        if ("serviceWorker" in navigator) {
            window.addEventListener("load", async () => {
                try {
                    const registration = await navigator.serviceWorker.register("/service-worker.js");
                    registration.addEventListener("updatefound", () => {
                        const worker = registration.installing;
                        if (!worker) return;
                        waitingServiceWorker = worker;
                        worker.addEventListener("statechange", () => {
                            if (worker.state === "installed" && navigator.serviceWorker.controller) {
                                showUpdateAvailable();
                            }
                        });
                    });
                } catch (error) {
                    console.warn("Service worker registration failed", error);
                }
            });
            navigator.serviceWorker.addEventListener("controllerchange", () => {
                if (reloadForUpdate) window.location.reload();
            });
        }

        window.addEventListener("beforeinstallprompt", event => {
            event.preventDefault();
            deferredPrompt = event;
            installBtn.style.display = "inline-block";
        });

        window.addEventListener("appinstalled", () => {
            deferredPrompt = null;
            installBtn.style.display = "none";
        });

        installBtn.addEventListener("click", async () => {
            if (!deferredPrompt) return;
            installBtn.disabled = true;
            deferredPrompt.prompt();
            const choice = await deferredPrompt.userChoice;
            if (choice.outcome !== "accepted") {
                installBtn.disabled = false;
            } else {
                installBtn.style.display = "none";
            }
            deferredPrompt = null;
        });

        reloadAppBtn.addEventListener("click", () => {
            if (waitingServiceWorker) {
                reloadForUpdate = true;
                waitingServiceWorker.postMessage({ type: "SKIP_WAITING" });
            } else {
                window.location.reload();
            }
        });
        openEditorBtn.addEventListener("click", openCurrentFileInEditor);
        openRecentBtn.addEventListener("click", () => {
            if (recentWorkspaces.value) switchWorkspacePath(recentWorkspaces.value);
        });
        recentWorkspaces.addEventListener("change", () => {
            if (recentWorkspaces.value) switchWorkspacePath(recentWorkspaces.value);
        });

        async function switchWorkspacePath(path) {
            if (!path) return;
            setStatus(`Opening workspace ${path}`);
            try {
                const data = await api("/api/workspace", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ path })
                });
                await loadWorkspace(data);
                setStatus(`Workspace ${data.name}`);
            } catch (error) {
                setStatus("Workspace error");
                addMessage("assistant", `Could not open workspace: ${error}`);
            }
        }

    async function switchRepo(path) {
      setStatus(`Opening repo ${path}`);
      try {
        const data = await api("/api/repo", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path })
        });
        await loadWorkspace(data);
        setStatus(`Repo ${data.activeRepo}`);
      } catch (error) {
        setStatus("Repo error");
        addMessage("assistant", `Could not open repo: ${error}`);
      }
    }

    async function switchWorkspace(event) {
      event.preventDefault();
      const path = $("workspacePath").value.trim();
      if (!path) return;
      setStatus("Opening workspace...");
      try {
        const data = await api("/api/workspace", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path })
        });
        await loadWorkspace(data);
        addMessage("assistant", `Workspace changed to ${data.root}`);
      } catch (error) {
        setStatus("Workspace error");
        addMessage("assistant", `Could not open workspace: ${error}`);
      }
    }

    function bindFileClicks(container) {
      container.onclick = async (event) => {
        const row = event.target.closest("[data-path]");
        if (!row) return;
        if (row.dataset.type === "dir") {
          toggleDirectory(row.dataset.path);
          return;
        }
        await openFile(row.dataset.path);
      };
    }

    function toggleDirectory(path) {
      const node = findTreeNode(state.tree, path);
      if (!node || node.type !== "dir") return;
      node.collapsed = !node.collapsed;
      showExplorer();
      setStatus(`${node.collapsed ? "Collapsed" : "Expanded"} ${node.path}`);
    }

    function findTreeNode(nodes, path) {
      for (const node of nodes) {
        if (node.path === path) return node;
        if (node.children) {
          const found = findTreeNode(node.children, path);
          if (found) return found;
        }
      }
      return null;
    }

    function setSideView(name) {
      document.querySelectorAll(".activity .icon").forEach(btn => btn.classList.toggle("active", btn.dataset.view === name));
      if (name === "explorer") showExplorer();
      if (name === "search") showSearch();
      if (name === "source") showSource();
      if (name === "run") showRun();
      if (name === "settings") showSettings();
    }

    function showExplorer() {
      $("sideHead").textContent = "Explorer";
      $("sideTool").className = "repo-list";
      $("sideTool").innerHTML = `<div class="muted">Repos</div>${state.repos.map(repo => `<button class="repo-button ${repo.path === state.activeRepo ? "active" : ""}" data-repo-path="${escapeHtml(repo.path)}">${escapeHtml(repo.name)}</button>`).join("")}`;
      $("sideTool").onclick = async (event) => {
        const button = event.target.closest("[data-repo-path]");
        if (!button) return;
        await switchRepo(button.dataset.repoPath);
      };
      $("tree").innerHTML = renderTree(state.tree);
      bindFileClicks($("tree"));
    }

    function showSearch() {
      $("sideHead").textContent = "Search";
      $("sideTool").className = "side-tool";
      $("sideTool").innerHTML = `<input id="searchBox" placeholder="Search files" /><button id="searchButton" class="small">Search</button>`;
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Enter a term to search filenames and text.</div>`;
      $("searchButton").addEventListener("click", runSearch);
      $("searchBox").addEventListener("keydown", event => { if (event.key === "Enter") runSearch(); });
      $("searchBox").focus();
    }

    async function runSearch() {
      const query = $("searchBox").value.trim();
      setStatus(`Searching ${query}`);
      const data = await api(`/api/search?q=${encodeURIComponent(query)}`);
      $("tree").innerHTML = data.results.length
        ? data.results.map(result => `<div class="result" data-path="${result.path}"><div class="path">${result.path}</div><div class="line">${result.line ? `Line ${result.line}: ` : ""}${escapeHtml(result.text)}</div></div>`).join("")
        : `<div class="muted" style="padding:8px">No results.</div>`;
      bindFileClicks($("tree"));
      setStatus("Ready");
    }

    async function showSource() {
      $("sideHead").textContent = "Source Control";
      $("sideTool").className = "side-tool";
      $("sideTool").innerHTML = `<button id="refreshGit" class="small">Refresh</button>`;
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Loading git status...</div>`;
      $("refreshGit").addEventListener("click", showSource);
      const data = await api("/api/git");
      $("tree").innerHTML = `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml(data.output)}</pre>`;
    }

    function showRun() {
      $("sideHead").textContent = "Run and Debug";
      $("sideTool").className = "side-tool";
      $("sideTool").innerHTML = `<button id="runDiagnostics" class="small">Run Diagnostics</button><button id="runTests" class="small">Run Tests</button><button id="runCloudAudit" class="small">Cloud Audit</button><button id="runKubectlDiagnostics" class="small">Kubernetes Diagnostics</button><button id="runPlatformReport" class="small">Platform Report</button><button id="showK8sMonitor" class="small">K8s Monitor</button>`;
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Run diagnostics, tests, cloud audits, read-only Kubernetes checks, saved platform reports, or open installed integrations. No arbitrary commands are executed.</div>`;
      $("runDiagnostics").addEventListener("click", async () => {
        await loadPanel("diagnostics");
        $("tree").innerHTML = `<div class="muted" style="padding:8px">Diagnostics refreshed in the bottom panel.</div>`;
      });
      $("runTests").addEventListener("click", runTests);
      $("runCloudAudit").addEventListener("click", runCloudAudit);
      $("runKubectlDiagnostics").addEventListener("click", runKubectlDiagnostics);
      $("runPlatformReport").addEventListener("click", runPlatformReport);
      $("showK8sMonitor").addEventListener("click", showK8sMonitor);
    }

    async function runTests() {
      setStatus("Running tests...");
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Running pytest...</div>`;
      const data = await api("/api/run-tests", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      $("tree").innerHTML = `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml(data.output || data.status)}</pre>`;
      setStatus(`Tests ${data.status}`);
    }

    async function runCloudAudit() {
      setStatus("Running cloud audit...");
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Auditing top-level folders as services...</div>`;
      try {
        const data = await api("/api/cloud-audit", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const inventory = data.inventory || {};
        const summary = `Services found: ${(inventory.services || []).length}\nDuplicate models: ${Object.keys(inventory.duplicateModels || {}).length}\nShared dependencies: ${Object.keys(inventory.sharedDependencies || {}).length}`;
        $("tree").innerHTML = `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml(summary)}</pre>`;
        $("panelBody").textContent = `${data.report}\n\n--- Inventory ---\n${JSON.stringify(inventory, null, 2)}`;
        setStatus(`Cloud audit ${data.status}`);
      } catch (error) {
        $("tree").innerHTML = `<div class="muted" style="padding:8px">Cloud audit failed.</div>`;
        $("panelBody").textContent = `Cloud audit failed: ${error}`;
        setStatus("Cloud audit error");
      }
    }

    async function runKubectlDiagnostics() {
      setStatus("Running Kubernetes diagnostics...");
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Reading kubectl contexts and cluster resources...</div>`;
      try {
        const data = await api("/api/kubectl-diagnostics", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const summary = [
          `kubectl: ${data.tools && data.tools.kubectl ? data.tools.kubectl : "not found"}`,
          `gcloud: ${data.tools && data.tools.gcloud ? data.tools.gcloud : "not found"}`,
          `current context: ${data.currentContext || "none"}`,
          `contexts: ${(data.contexts || []).length}`,
          `namespaces: ${(data.namespaces || []).length}`,
          `deployments: ${(data.workloads || []).length}`,
          `pods: ${(data.pods || []).length}`,
          `services: ${(data.services || []).length}`,
          `repo matches: ${(data.repoMatches || []).length}`,
          `github action deploy signals: ${(data.githubActions || []).length}`
        ].join("\n");
        $("tree").innerHTML = `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml(summary)}</pre>`;
        $("panelBody").textContent = renderKubectlReport(data);
        setStatus("Kubernetes diagnostics ready");
      } catch (error) {
        $("tree").innerHTML = `<div class="muted" style="padding:8px">Kubernetes diagnostics failed.</div>`;
        $("panelBody").textContent = `Kubernetes diagnostics failed: ${error}`;
        setStatus("Kubernetes diagnostics error");
      }
    }

    function renderKubectlReport(data) {
      return [
        "# Kubernetes Diagnostics",
        "",
        "## Tools",
        `kubectl: ${data.tools && data.tools.kubectl ? data.tools.kubectl : "not found"}`,
        `gcloud: ${data.tools && data.tools.gcloud ? data.tools.gcloud : "not found"}`,
        "",
        "## Contexts",
        `Current: ${data.currentContext || "none"}`,
        ...(data.contexts || []).map(context => `- ${context}`),
        "",
        "## Workloads",
        ...(data.workloads || []).map(item => `- ${item.namespace}/${item.name} replicas=${item.replicas} available=${item.available} images=${(item.images || []).join(", ")}`),
        "",
        "## Pods",
        ...(data.pods || []).slice(0, 80).map(item => `- ${item.namespace}/${item.name} phase=${item.phase} restarts=${item.restarts} images=${(item.images || []).join(", ")}`),
        "",
        "## Services",
        ...(data.services || []).map(item => `- ${item.namespace}/${item.name} type=${item.type} selector=${JSON.stringify(item.selector || {})}`),
        "",
        "## Repo Matches",
        ...(data.repoMatches || []).map(item => `- ${(item.workload || item.pod)} -> ${(item.repos || []).join(", ")} images=${(item.images || []).join(", ")}`),
        "",
        "## GitHub Actions Deployment Signals",
        ...(data.githubActions || []).map(item => `- ${item.path}: ${(item.signals || []).join(", ")}\n${item.snippet || ""}`),
        "",
        "## Notes",
        ...((data.notes || []).length ? data.notes.map(note => `- ${note}`) : ["- No notes."])
      ].join("\n");
    }

    async function runPlatformReport() {
      setStatus("Building platform report...");
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Scanning services, models, deployment workflows, and Kubernetes diagnostics...</div>`;
      try {
        const data = await api("/api/platform-report", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const summary = data.summary || {};
        $("tree").innerHTML = `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml([
          `status: ${data.status}`,
          `services: ${summary.services || 0}`,
          `databases: ${summary.databases || 0}`,
          `workloads: ${summary.kubernetesWorkloads || 0}`,
          `pods: ${summary.kubernetesPods || 0}`,
          `findings: ${summary.findings || 0}`,
          "",
          "Reports:",
          ...(data.reports || []).map(report => `- ${report.path}`)
        ].join("\n"))}</pre>`;
        $("tree").innerHTML += renderReportLinks(data.reports || []);
        $("panelBody").innerHTML = renderPlatformReport(data);
        setStatus("Platform report ready");
      } catch (error) {
        $("tree").innerHTML = `<div class="muted" style="padding:8px">Platform report failed.</div>`;
        $("panelBody").textContent = `Platform report failed: ${error}`;
        setStatus("Platform report error");
      }
    }

    function renderPlatformReport(data) {
      const reports = data.reports || [];
      if (!reports.length) return "No reports were generated.";
      return [
        renderReportLinks(reports),
        `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml(reports.map(report => `# ${report.path}\n\n${report.content || ""}`).join("\n\n---\n\n"))}</pre>`
      ].join("");
    }

    function renderReportLinks(reports) {
      if (!reports.length) return "";
      return `<div class="report-links">${reports.map(report => {
        const href = `/reports?path=${encodeURIComponent(report.path)}`;
        return `<a href="${href}" target="_blank" rel="noopener">${escapeHtml(report.name || report.path)}</a>`;
      }).join("")}</div>`;
    }

    async function showK8sMonitor() {
      setStatus("Checking k8s-monitor integration...");
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Checking integrations/k8s-monitor...</div>`;
      try {
        const data = await api("/api/integrations/k8s-monitor");
        $("tree").innerHTML = renderK8sMonitorSummary(data);
        $("panelBody").innerHTML = renderK8sMonitorPanel(data);
        setStatus(data.running ? "K8s monitor running" : data.installed ? "K8s monitor installed (not running)" : "K8s monitor not installed");
        if (data.installed) {
          const startBtn = document.getElementById("k8sStartBtn");
          const stopBtn = document.getElementById("k8sStopBtn");
          if (startBtn) startBtn.addEventListener("click", async () => {
            setStatus("Starting k8s-monitor...");
            startBtn.disabled = true;
            const result = await api("/api/integrations/k8s-monitor/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
            if (result.started) {
              await new Promise(r => setTimeout(r, 2500));
              showK8sMonitor();
            } else {
              setStatus("Start failed: " + (result.error || "unknown error"));
              startBtn.disabled = false;
            }
          });
          if (stopBtn) stopBtn.addEventListener("click", async () => {
            setStatus("Stopping k8s-monitor...");
            stopBtn.disabled = true;
            await api("/api/integrations/k8s-monitor/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
            await new Promise(r => setTimeout(r, 800));
            showK8sMonitor();
          });
        }
      } catch (error) {
        $("tree").innerHTML = `<div class="muted" style="padding:8px">K8s monitor check failed.</div>`;
        $("panelBody").textContent = `K8s monitor check failed: ${error}`;
        setStatus("K8s monitor error");
      }
    }

    function renderK8sMonitorSummary(data) {
      const lines = [
        data.name || "ForgeOps / k8s-monitor",
        `installed: ${data.installed ? "yes" : "no"}`,
        data.installed ? `running: ${data.running ? "yes" : "no"}` : "",
        `path: ${data.path || "integrations/k8s-monitor"}`,
        data.commit ? `commit: ${data.commit}` : "",
        data.branch ? `branch: ${data.branch}` : ""
      ].filter(Boolean).join("\n");
      let controls = "";
      if (data.installed) {
        const startBtn = `<button id="k8sStartBtn" class="small"${data.running ? " disabled" : ""}>Start</button>`;
        const stopBtn = `<button id="k8sStopBtn" class="small"${!data.running ? " disabled" : ""}>Stop</button>`;
                const openLink = data.running
                    ? `<a href="${escapeHtml(data.dashboardUrl)}" target="_blank" rel="noopener">Open ForgeOps dashboard</a>`
          : "";
        const docsLink = `<a href="${escapeHtml(data.docsUrl)}" target="_blank" rel="noopener">Docs</a>`;
        controls = `<div class="report-links">${startBtn}${stopBtn}${openLink}${docsLink}</div>`;
      }
      return `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml(lines)}</pre>${controls}`;
    }

    function renderK8sMonitorPanel(data) {
      if (data.running) {
        return `<div style="display:flex;flex-direction:column;height:100%;gap:8px;padding:8px">
          <div style="color:#d4d4d4;font-size:13px">ForgeOps dashboard — <a href="${escapeHtml(data.dashboardUrl)}" target="_blank" rel="noopener" style="color:#4fc3f7">open in new tab</a></div>
          <iframe src="${escapeHtml(data.dashboardUrl)}" style="flex:1;width:100%;border:1px solid #3c3c3c;border-radius:4px;background:#1e1e1e" title="ForgeOps k8s-monitor dashboard"></iframe>
        </div>`;
      }
      const startCommands = (data.startCommands || []).map(cmd => `- ${cmd}`).join("\n");
      const notes = (data.notes || []).map(note => `- ${note}`).join("\n");
      const markdown = [
        "# ForgeOps / k8s-monitor Integration",
        "",
        `Installed: ${data.installed ? "yes" : "no"}`,
        `Path: ${data.path || "integrations/k8s-monitor"}`,
        `Repository: ${data.repository || ""}`,
        data.commit ? `Commit: ${data.commit}` : "",
        "",
        "## Links",
        data.installed ? `- Dashboard: ${data.dashboardUrl}` : "- Dashboard link appears after the submodule is installed.",
        `- Docs: ${data.docsUrl || ""}`,
        "",
        "## Install",
        `- ${data.installCommand || "git submodule update --init --recursive integrations/k8s-monitor"}`,
        "",
        "## Start",
        startCommands || "- Start command unavailable.",
        "",
        "## Notes",
        notes || "- No notes."
      ].filter(line => line !== "").join("\n");
      return `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml(markdown)}</pre>`;
    }

    async function showSettings() {
      $("sideHead").textContent = "Settings";
      $("sideTool").className = "side-tool";
      $("tree").innerHTML = `<div class="muted" style="padding:8px">Loading model settings...</div>`;
      const data = await api("/api/settings");
      state.settings = data.settings;
      renderSettingsForm(data);
      await refreshModels(false);
    }

    const PROVIDER_LABELS = {
      "ollama": "Ollama (local)",
      "openai-compatible": "OpenAI-compatible (custom / self-hosted)",
      "openai": "OpenAI (ChatGPT)",
      "anthropic": "Anthropic (Claude)"
    };
    const WORK_MODES = ["agent", "plan", "debug", "hints"];
    const MODE_LABELS = { agent: "Agent", plan: "Plan", debug: "Debug", hints: "Hints" };

    function providerOptionsHtml(selected) {
      return Object.keys(PROVIDER_LABELS).map(value =>
        `<option value="${value}" ${value === selected ? "selected" : ""}>${PROVIDER_LABELS[value]}</option>`
      ).join("");
    }

    function modeProviderOptionsHtml(selected) {
      const options = [`<option value="">(use default provider)</option>`];
      for (const value of Object.keys(PROVIDER_LABELS)) {
        options.push(`<option value="${value}" ${value === selected ? "selected" : ""}>${PROVIDER_LABELS[value]}</option>`);
      }
      return options.join("");
    }

    function renderSettingsForm(data, modelData = null) {
      const settings = data.settings || {};
      const modeProviders = settings.mode_providers || {};
      const providers = settings.providers || {};
      const models = modelData && modelData.status === "pass" ? modelData.models || [] : [];
      const modelControl = models.length
        ? `<select id="settingsModel">${models.map(model => `<option value="${escapeHtml(model)}" ${model === settings.model ? "selected" : ""}>${escapeHtml(model)}</option>`).join("")}</select>`
        : `<input id="settingsModel" value="${escapeHtml(settings.model || "")}" />`;
      $("sideTool").innerHTML = `
        <label>Provider
          <select id="settingsProvider">${providerOptionsHtml(settings.provider)}</select>
        </label>
        <label>Model${modelControl}</label>
        <label>Ollama URL<input id="settingsOllamaUrl" value="${escapeHtml(settings.ollama_url || "")}" /></label>
        <label>Remote API Base<input id="settingsApiBaseUrl" placeholder="https://api.openai.com/v1" value="${escapeHtml(settings.api_base_url || "")}" /></label>
        <label>API Key Env Var<input id="settingsApiKeyEnvVar" value="${escapeHtml(settings.api_key_env_var || "OPENAI_API_KEY")}" /></label>
        <label>Timeout Seconds<input id="settingsTimeout" type="number" min="1" value="${escapeHtml(settings.timeout_seconds || 120)}" /></label>
        <button id="refreshModels" class="small">Refresh Models</button>
        <button id="saveSettings" class="small">Save Settings</button>
        <button id="testSettings" class="small">Test Connection</button>
        <div class="muted" style="margin-top:12px;padding-top:10px;border-top:1px solid var(--line)">
          Provider per work type (optional, your choice) &mdash; each mode below uses the default
          provider above unless you assign it a different one.
        </div>
        ${WORK_MODES.map(mode => `
        <label>${MODE_LABELS[mode]}
          <select id="modeProvider_${mode}">${modeProviderOptionsHtml(modeProviders[mode] || "")}</select>
        </label>`).join("")}
        <div class="muted" style="margin-top:12px;padding-top:10px;border-top:1px solid var(--line)">
          Model override for a secondary provider (only used when picked for a work type above;
          otherwise its built-in default model is used).
        </div>
        <label>Claude model<input id="providerModel_anthropic" placeholder="claude-sonnet-5" value="${escapeHtml((providers.anthropic || {}).model || "")}" /></label>
        <label>ChatGPT model<input id="providerModel_openai" placeholder="gpt-4.1" value="${escapeHtml((providers.openai || {}).model || "")}" /></label>
      `;
      const modelStatus = modelData ? `\nModel discovery: ${modelData.status}\n${modelData.output || ""}` : "";
      $("tree").innerHTML = `<pre class="settings-status" style="background:transparent;padding:8px;color:#d4d4d4">Saved at ${escapeHtml(data.path)}\nAPI key env available: ${data.apiKeyAvailable ? "yes" : "no"}${escapeHtml(modelStatus)}</pre>`;
      $("settingsProvider").addEventListener("change", () => refreshModels(true));
      $("settingsOllamaUrl").addEventListener("change", () => refreshModels(true));
      $("settingsApiBaseUrl").addEventListener("change", () => refreshModels(true));
      $("settingsApiKeyEnvVar").addEventListener("change", () => refreshModels(true));
      $("refreshModels").addEventListener("click", () => refreshModels(true));
      $("saveSettings").addEventListener("click", saveSettings);
      $("testSettings").addEventListener("click", testSettings);
    }

    function collectSettingsForm() {
      const mode_providers = {};
      for (const mode of WORK_MODES) {
        const el = document.getElementById(`modeProvider_${mode}`);
        if (el && el.value) mode_providers[mode] = el.value;
      }
      const providers = {
        anthropic: { model: (document.getElementById("providerModel_anthropic") || {}).value?.trim() || "" },
        openai: { model: (document.getElementById("providerModel_openai") || {}).value?.trim() || "" }
      };
      return {
        provider: $("settingsProvider").value,
        model: $("settingsModel").value.trim(),
        ollama_url: $("settingsOllamaUrl").value.trim(),
        api_base_url: $("settingsApiBaseUrl").value.trim(),
        api_key_env_var: $("settingsApiKeyEnvVar").value.trim(),
        timeout_seconds: Number($("settingsTimeout").value || 120),
        mode_providers,
        providers
      };
    }

    async function saveSettings() {
      setStatus("Saving settings...");
      const data = await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectSettingsForm())
      });
      state.settings = data.settings;
      renderSettingsForm(data);
      setStatus("Settings saved");
      await refreshModels(false);
    }

    async function testSettings() {
      setStatus("Testing settings...");
      const data = await api("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectSettingsForm())
      });
      $("tree").innerHTML = `<pre style="background:transparent;padding:8px;color:#d4d4d4">${escapeHtml(data.status)}\n${escapeHtml(data.output)}</pre>`;
      setStatus(`Settings ${data.status}`);
    }

    async function refreshModels(showLoading) {
      if (showLoading) setStatus("Loading models...");
      const payload = collectSettingsForm();
      const modelData = await api("/api/settings/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      state.settings = payload;
      renderSettingsForm({ settings: payload, path: ".bb/settings.json", apiKeyAvailable: modelData.status === "pass" || payload.provider === "ollama" }, modelData);
      setStatus(modelData.status === "pass" ? "Models loaded" : "Model discovery failed");
    }

    async function openFile(path) {
      setStatus(`Opening ${path}`);
      const data = await api(`/api/file?path=${encodeURIComponent(path)}`);
      state.activeFile = data.path;
      state.activeLanguage = data.language || "text";
      if (!state.openFiles.includes(data.path)) state.openFiles.push(data.path);
      $("activeTab").textContent = data.path;
      $("editor").innerHTML = highlightCode(data.content, state.activeLanguage);
      await loadLint(data.path);
      setStatus(`Opened ${data.path}`);
    }

    async function loadPanel(name) {
      document.querySelectorAll(".panel-tabs button").forEach(btn => btn.classList.toggle("active", btn.dataset.panel === name));
      if (name === "diagnostics") state.panels[name] = (await api("/api/diagnostics")).markdown;
      if (name === "lint") state.panels[name] = renderLintPanel();
      if (name === "context") state.panels[name] = (await api("/api/context")).markdown;
      if (name === "buildly") state.panels[name] = "Buildly way:\n\n- Python-first implementation\n- Docker-first local setup\n- No Makefiles\n- Use ops/startup.sh when useful\n- Keep /devdocs current\n- Minimal but useful tests\n- Cloud native means explicit services, env vars, health checks, and deployment boundaries\n- AI assists planning/debugging/hints, with user approval for changes";
      $("panelBody").style.whiteSpace = name === "runs" ? "normal" : "pre-wrap";
      if (name === "runs") {
        const oc = (await api("/api/opencode-status")).opencode || {};
        $("panelBody").innerHTML = `<div><strong>Agent runs</strong>
          <p>${escapeHtml(oc.error || "Start tasks in Agent Chat. These are the same runs, approvals and results.")}</p>
          <button id="focusAgentComposer">New agent task</button>
          <button id="refreshAgentRuns">Refresh</button>
          <div id="agentRuns"></div></div>`;
        $("focusAgentComposer").onclick = () => { document.querySelector('[data-mode="agent"]').click(); $("prompt").focus(); };
        $("refreshAgentRuns").onclick = refreshAgentRuns;
        renderAgentRuns();
        await refreshAgentRuns();
      } else {
        $("panelBody").textContent = state.panels[name] || "";
      }
    }

    const agentTerminal = new Set(["completed", "needs_review", "failed", "cancelled"]);
    const pendingAgentActions = new Set();
    let agentPollTimer;
    let agentRefreshBusy = false;
    let agentLastSync = 0;
    let agentSyncError = false;

    function renderAgentLiveStatus() {
      const host = $("agentLiveStatus");
      const run = state.agentRuns.find(r => r.details?.repository === state.root && !agentTerminal.has(r.status));
      host.hidden = !run;
      if (!run) return;
      const d = run.details || {};
      const waiting = (d.permissions || []).length > 0 && d.approval_mode !== "run";
      const stale = agentSyncError || Date.now() - agentLastSync > 10000;
      const seconds = Math.max(0, Math.floor((Date.now() - Date.parse(run.started_at)) / 1000));
      const elapsed = Number.isFinite(seconds) ? `${Math.floor(seconds / 60)}m ${seconds % 60}s` : "";
      const quiet = d.activity_at ? Math.max(0, Math.floor(Date.now()/1000 - d.activity_at)) : 0;
      const heartbeat = d.runtime_checked_at ? Math.max(0, Math.floor(Date.now()/1000 - d.runtime_checked_at)) : null;
      const title = stale ? "Connection interrupted · reconnecting" : waiting ? "Your approval is needed" : run.progress_message;
      const detail = stale ? "The last known run is still shown. Execution status is unconfirmed." :
        heartbeat !== null && heartbeat > 15 ? `Runtime has not responded for ${heartbeat}s.` :
        quiet > 20 ? `No new model or tool output for ${quiet}s. ${heartbeat !== null ? 'Runtime checked '+heartbeat+'s ago.' : ''}` :
        heartbeat !== null ? `Runtime checked ${heartbeat}s ago` : "Starting up · waiting for runtime";
      const stopping = run.status === "cancelling";
      host.className = 'agent-live-status ' + (waiting || stale ? 'attention' : 'working');
      const structure = JSON.stringify([run.id, waiting, stopping, d.approval_mode]);
      if (host._structure !== structure) {
      host._structure = structure;
      host.innerHTML = `<div role="status"><span class="agent-pulse" aria-hidden="true"></span><strong data-live-title></strong></div>
        <small data-live-model></small><small data-live-detail></small>
        <div class="agent-live-actions"><button data-show-activity>Activity & changes</button>
        ${waiting ? '<button data-show-approval>Review approval ↓</button>' : ''}
        ${!stopping ? `<button data-run="${escapeHtml(run.id)}" data-agent-action="${d.approval_mode === 'run' ? 'ask' : 'run'}">${d.approval_mode === 'run' ? 'Ask before actions' : 'Allow all for this task'}</button>` : ''}
        <button data-run="${escapeHtml(run.id)}" data-agent-action="cancel" ${stopping ? 'disabled' : ''}>${stopping ? 'Stopping…' : 'Stop'}</button></div>
        ${d.approval_mode === 'run' ? '<small>All actions approved for this task only.</small>' : ''}`;
      }
      host.querySelector('[data-live-title]').textContent = title;
      host.querySelector('[data-live-model]').textContent = `${d.model || ''} · ${elapsed}`;
      host.querySelector('[data-live-detail]').textContent = detail;
      host.querySelectorAll('[data-agent-action]').forEach(button => {
        button.disabled = stopping || pendingAgentActions.has(run.id + ':cancel');
      });
    }
    setInterval(renderAgentLiveStatus, 1000);

    function agentCard(run) {
      const d = run.details || {};
      const live = !agentTerminal.has(run.status);
      const stopping = run.status === "cancelling";
      const permissions = stopping ? "" : (d.permissions || []).map(p => `<div class="agent-permission">
        <strong>Approval: ${escapeHtml(p.permission || "tool")}</strong>
        <pre>${escapeHtml(JSON.stringify({patterns:p.patterns, metadata:p.metadata}, null, 2))}</pre>
        <button data-run="${escapeHtml(run.id)}" data-request="${escapeHtml(p.id)}" data-agent-action="once">Allow once</button>
        <button data-run="${escapeHtml(run.id)}" data-request="${escapeHtml(p.id)}" data-agent-action="reject">Reject</button></div>`).join("");
      const label = run.status === "needs_review" ? "Needs review" : run.status;
      return `<div class="agent-question">${escapeHtml(d.task || run.label)}</div><span class="agent-status">${escapeHtml(label)}</span>
        <p>${live ? escapeHtml(run.progress_message) : ""} ${live ? `<button data-run="${escapeHtml(run.id)}" data-agent-action="cancel" ${stopping ? "disabled" : ""}>${stopping ? "Cancelling…" : "Cancel"}</button>` : ""}</p>
        ${permissions}
        <div class="agent-output">${renderMarkdown(live ? d.output || "" : run.summary || "")}</div>
        ${!live && ((run.files_changed || []).length || run.status !== "completed") ? `<p class="muted">${escapeHtml(d.verification || ((run.files_changed || []).length ? "Review retained changes before applying them." : "No file changes were collected."))}</p>` : ""}
        ${d.recovered_tool_errors ? `<p>Recovered operations: ${d.recovered_tool_errors}</p>` : ""}
        ${(d.tools || []).length ? `<details data-section="tools"><summary>Tool results</summary><pre>${escapeHtml(JSON.stringify(d.tools, null, 2))}</pre></details>` : ""}
        ${(run.files_changed || []).length ? `<details data-section="diff"><summary>Review changes (${(run.files_changed || []).length} files)</summary>
          <p>Worktree: ${escapeHtml(d.worktree || "Preparing…")}</p>
          <p>Patch: ${escapeHtml(d.patch_path || "Available when execution stops")}</p>
          <pre>${escapeHtml(d.diff || "")}</pre></details>` : ""}`;
    }

    function updateRunCard(node, run) {
      const snapshot = JSON.stringify({...run, details:{...run.details, runtime_checked_at:undefined, activity_at:undefined}});
      if (node._runSnapshot === snapshot) return;
      const open = new Set([...node.querySelectorAll("details[open]")].map(d => d.dataset.section));
      node.innerHTML = agentCard(run);
      node.querySelectorAll("details").forEach(d => d.open = open.has(d.dataset.section));
      node._runSnapshot = snapshot;
    }

    function renderAgentRuns() {
      const messages = $("messages");
      const followOutput = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 80;
      const runs = state.agentRuns.filter(r => r.details?.repository === state.root && (r.details.thread_id || "") === (window.taskMenu?.id || ""));
      const ids = new Set(runs.map(r => r.id));
      $("messages").querySelectorAll("[data-chat-run]").forEach(n => { if (!ids.has(n.dataset.chatRun)) n.remove(); });
      const panel = $("agentRuns");
      if (panel) panel.querySelectorAll("[data-panel-run]").forEach(n => { if (!ids.has(n.dataset.panelRun)) n.remove(); });
      for (const run of runs) {
        let chat = [...$("messages").querySelectorAll("[data-chat-run]")].find(n => n.dataset.chatRun === run.id);
        if (!chat) {
          chat = document.createElement("article"); chat.className = "msg assistant agent-run";
          chat.dataset.chatRun = run.id; $("messages").appendChild(chat);
        }
        updateRunCard(chat, run);
        if (panel) {
          let card = [...panel.querySelectorAll("[data-panel-run]")].find(n => n.dataset.panelRun === run.id);
          if (!card) { card = document.createElement("article"); card.className = "agent-run"; card.dataset.panelRun = run.id; panel.prepend(card); }
          updateRunCard(card, run);
        }
      }
      document.querySelectorAll("[data-agent-action]").forEach(button => {
        if (pendingAgentActions.has(button.dataset.run + ":" + (button.dataset.request || "cancel"))) button.disabled = true;
      });
      updateAgentComposer();
      renderAgentLiveStatus();
      if (followOutput) messages.scrollTop = messages.scrollHeight;
    }

    function updateAgentComposer() {
      const agent = state.mode === "agent";
      const busy = state.agentRuns.some(r => !agentTerminal.has(r.status));
      $("send").disabled = !state.root || state.sending || (agent && busy);
      const continuing = window.composerHistory?.hasMessages() || state.agentRuns.some(r => r.details?.repository === state.root && (r.details.thread_id || "") === (window.taskMenu?.id || ""));
      $("send").textContent = state.sending ? "Sending…" : agent && busy ? "Agent running" : agent && !continuing ? "Start agent" : "Send";
      $("send").title = "Return to send · Shift+Return for a new line · ↑ ↓ recall prompts";
      $("prompt").placeholder = agent ? "Describe a task for this repository…" : "Ask for advice about this workspace…";
      $("approvalBadge").textContent = agent ? (state.agentRuns.some(r => r.details?.repository === state.root && !agentTerminal.has(r.status) && r.details?.approval_mode === "run") ? "Task approved" : "Ask before actions") : "Advice only";
    }

    async function refreshAgentRuns() {
      clearTimeout(agentPollTimer);
      if (agentRefreshBusy) return;
      agentRefreshBusy = true;
      const root = state.root;
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 10000);
      try {
        const data = await api("/run-panel/runs", {signal:controller.signal});
        if (root !== state.root) return;
        agentLastSync = Date.now(); agentSyncError = false;
        state.agentRuns = (data.runs || []).filter(r => r.provider === "opencode");
        renderAgentRuns();
      } catch (error) { agentSyncError = true; renderAgentLiveStatus(); setStatus(`Run updates unavailable: ${error}`); }
      finally {
        clearTimeout(timeout);
        agentRefreshBusy = false;
        // Continue polling after terminal states to observe runs started in another client.
        agentPollTimer = setTimeout(refreshAgentRuns, state.agentRuns.some(r => !agentTerminal.has(r.status)) ? 1000 : 5000);
      }
    }

    async function agentAction(button) {
      const id = button.dataset.run;
      const action = button.dataset.agentAction;
      if (action === "run" && !confirm("Allow all actions for this task? This includes edits, shell commands, external paths, and enabled MCP tools. Commands and tools can affect your machine or external services. Approval ends with this task; choose Ask before actions to revoke future approvals.")) return;
      const key = id + ":" + (button.dataset.request || "cancel");
      if (pendingAgentActions.has(key)) return;
      pendingAgentActions.add(key);
      renderAgentRuns();
      try {
        const path = action === "cancel" ? "cancel" : "permission";
        const payload = action === "cancel" ? {} : {request_id:button.dataset.request, reply:action};
        const response = await api(`/run-panel/runs/${encodeURIComponent(id)}/${path}`, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)});
        if (path === "cancel") state.agentRuns = state.agentRuns.map(r => r.id === id ? response : r);
        await refreshAgentRuns();
      } catch (error) { setStatus(String(error)); }
      finally {
        pendingAgentActions.delete(key);
        // Clear cached cards so shared controls are re-enabled after a rejected/stale request.
        document.querySelectorAll(".agent-run").forEach(n => n._runSnapshot = null);
        renderAgentRuns();
      }
    }

    document.addEventListener("click", event => {
      if (event.target.closest('[data-show-activity]')) loadPanel('activity');
      if (event.target.closest('[data-show-approval]')) $("messages").querySelector('.agent-permission')?.scrollIntoView({block:'center',behavior:'smooth'});
      const button = event.target.closest("button[data-agent-action]");
      if (button) agentAction(button);
    });

    async function loadLint(path) {
      try {
        state.lint = await api(`/api/lint?path=${encodeURIComponent(path)}`);
      } catch (error) {
        state.lint = { diagnostics: [{ severity: "error", line: 1, message: String(error) }] };
      }
      const lintButton = document.querySelector('.panel-tabs button[data-panel="lint"]');
      if (lintButton && lintButton.classList.contains("active")) await loadPanel("lint");
    }

    function renderLintPanel() {
      if (!state.activeFile) return "Open a Python or JavaScript file to see lint and syntax diagnostics.";
      if (!state.lint || !state.lint.diagnostics) return "No lint data.";
      if (!state.lint.diagnostics.length) return `${state.activeFile}\n\nNo lint issues found.`;
      return `${state.activeFile}\n\n` + state.lint.diagnostics.map(item => `${item.severity.toUpperCase()} line ${item.line}: ${item.message}`).join("\n");
    }

    function addMessage(role, text) {
      const div = document.createElement("div");
      div.className = `msg ${role}`;
      if (role === "assistant") {
        div.innerHTML = renderMarkdown(text);
      } else {
        div.textContent = text;
      }
      $("messages").appendChild(div);
      $("messages").scrollTop = $("messages").scrollHeight;
    }

    async function sendMessage() {
      const message = $("prompt").value.trim();
      if (!message || $("send").disabled) return;
      const draft = $("prompt").value;
      const mode = state.mode;
      const root = state.root;
      state.sending = true;
      updateAgentComposer();
      const loading = addLoadingMessage();
      try {
        const response = await api("/api/chat", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({message, mode, root, thread:window.taskMenu?.id || "", openFiles: state.openFiles})
        });
        if (root !== state.root) return;
        window.composerHistory?.sent(message);
        if ($("prompt").value === draft) $("prompt").value = "";
        if (response.run) {
          state.agentRuns = [...state.agentRuns.filter(r => r.id !== response.run.id), response.run];
          renderAgentRuns();
          await refreshAgentRuns();
        } else {
          addMessage("user", message);
          addMessage("assistant", response.content);
        }
        $("messages").scrollTop = $("messages").scrollHeight;
        setStatus(response.run ? "Agent started" : "Ready");
      } catch (error) {
        addMessage("assistant", `Request failed: ${error}`);
        setStatus("Error");
      } finally {
        loading.remove();
        state.sending = false;
        updateAgentComposer();
      }
    }

    function addLoadingMessage() {
      const div = document.createElement("div");
      div.className = "msg assistant loading";
      div.innerHTML = `<span class="spinner"></span><span>Thinking with ${state.mode} mode...</span>`;
      $("messages").appendChild(div);
      $("messages").scrollTop = $("messages").scrollHeight;
      return div;
    }

    function addEditSuggestions(edits) {
      if (!edits || !edits.length) return;
      const n = edits.length;
      const msg = document.createElement("div");
      msg.className = "msg assistant";
      msg.innerHTML = `<div style="margin-bottom:8px">I have identified <strong>${n}</strong> code change${n > 1 ? "s" : ""} to implement. Review before applying?</div><div class="edit-actions" style="display:flex;gap:8px"><button class="small review-btn">Review Changes</button><button class="small decline-btn" style="background:#3a3d41;color:#aaa">No Thanks</button></div>`;
      msg.querySelector(".review-btn").addEventListener("click", () => { msg.remove(); showEditDiffs(edits); });
      msg.querySelector(".decline-btn").addEventListener("click", () => {
        msg.querySelector(".edit-actions").remove();
        msg.querySelector("div").textContent = `Declined ${n} suggested change${n > 1 ? "s" : ""}.`;
      });
      $("messages").appendChild(msg);
      $("messages").scrollTop = $("messages").scrollHeight;
    }

    function showEditDiffs(edits) {
      const container = document.createElement("div");
      container.className = "msg assistant";
      const pending = new Set(edits.map((_, i) => i));
      const batchBar = document.createElement("div");
      batchBar.className = "edit-batch";
      batchBar.innerHTML = `<span style="color:var(--muted)">${edits.length} change${edits.length > 1 ? "s" : ""}</span><button class="small approve-all-btn">Approve All</button><button class="small skip-all-btn" style="background:#3a3d41;color:#aaa">Skip All</button>`;
      container.appendChild(batchBar);
      const cards = edits.map((edit, index) => {
        const diffSrc = edit.find !== undefined
          ? { old: edit.find, upd: edit.replace }
          : { old: edit.original || "", upd: edit.content || "" };
        const diffLines = collapseContext(computeLineDiff(diffSrc.old, diffSrc.upd));
        const card = document.createElement("div");
        card.className = "edit-card";
        card.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;min-width:0"><code style="color:#d7ba7d;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1">${escapeHtml(edit.path)}</code><span class="edit-status" style="color:var(--muted);flex-shrink:0">pending</span></div><div style="font-size:11px;color:var(--muted)">${escapeHtml(edit.summary)}</div><details><summary>Show diff</summary><div class="diff-view">${renderDiff(diffLines)}</div></details><div style="display:flex;gap:6px"><button class="small approve-btn">Approve</button><button class="small skip-btn" style="background:#3a3d41;color:#aaa">Skip</button></div>`;
        card.querySelector(".approve-btn").addEventListener("click", () => applyEditChange(edit, card, pending, index));
        card.querySelector(".skip-btn").addEventListener("click", () => skipEditChange(card, pending, index));
        container.appendChild(card);
        return card;
      });
      batchBar.querySelector(".approve-all-btn").addEventListener("click", async () => {
        batchBar.querySelector(".approve-all-btn").disabled = true;
        batchBar.querySelector(".skip-all-btn").disabled = true;
        for (let i = 0; i < edits.length; i++) {
          if (pending.has(i)) await applyEditChange(edits[i], cards[i], pending, i);
        }
      });
      batchBar.querySelector(".skip-all-btn").addEventListener("click", () => {
        [...pending].forEach(i => skipEditChange(cards[i], pending, i));
        batchBar.querySelector(".approve-all-btn").disabled = true;
        batchBar.querySelector(".skip-all-btn").disabled = true;
      });
      $("messages").appendChild(container);
      $("messages").scrollTop = $("messages").scrollHeight;
    }

    async function applyEditChange(edit, card, pending, index) {
      if (!pending.has(index)) return;
      const statusEl = card.querySelector(".edit-status");
      statusEl.textContent = "applying\u2026";
      statusEl.style.color = "var(--yellow)";
      try {
        await api("/api/apply-edit", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: edit.path, content: edit.content })
        });
        pending.delete(index);
        card.style.opacity = "0.75";
        statusEl.textContent = "\u2713 applied";
        statusEl.style.color = "var(--green)";
        card.querySelector(".approve-btn").disabled = true;
        card.querySelector(".skip-btn").disabled = true;
        await openFile(edit.path);
                addMessage("assistant", `Applied change to ${edit.path}.`);
        setStatus(`Applied ${edit.path}`);
      } catch (err) {
        statusEl.textContent = "error";
        statusEl.style.color = "var(--red)";
                addMessage("assistant", `Failed to apply ${edit.path}: ${String(err)}`);
        setStatus(`Failed to apply ${edit.path}`);
      }
    }

    function skipEditChange(card, pending, index) {
      if (!pending.has(index)) return;
      pending.delete(index);
      card.style.opacity = "0.5";
      const statusEl = card.querySelector(".edit-status");
      statusEl.textContent = "\u2717 skipped";
      statusEl.style.color = "var(--muted)";
      card.querySelector(".approve-btn").disabled = true;
      card.querySelector(".skip-btn").disabled = true;
    }

    function computeLineDiff(oldText, newText) {
      const a = (oldText || "").split("\n");
      const b = (newText || "").split("\n");
      if (a.length > 400 || b.length > 400) {
        return [
          { type: "remove", text: `(${a.length} lines removed)` },
          { type: "add", text: `(${b.length} lines added \u2014 apply to see full result)` }
        ];
      }
      const m = a.length, n = b.length;
      const dp = Array.from({ length: m + 1 }, () => new Int32Array(n + 1));
      for (let i = 1; i <= m; i++)
        for (let j = 1; j <= n; j++)
          dp[i][j] = a[i-1] === b[j-1] ? dp[i-1][j-1] + 1 : Math.max(dp[i-1][j], dp[i][j-1]);
      const diff = [];
      let i = m, j = n;
      while (i > 0 || j > 0) {
        if (i > 0 && j > 0 && a[i-1] === b[j-1]) { diff.unshift({ type: "same", text: a[i-1] }); i--; j--; }
        else if (j > 0 && (i === 0 || dp[i][j-1] >= dp[i-1][j])) { diff.unshift({ type: "add", text: b[j-1] }); j--; }
        else { diff.unshift({ type: "remove", text: a[i-1] }); i--; }
      }
      return diff;
    }

    function collapseContext(diffLines, ctx = 3) {
      const changed = diffLines.reduce((acc, l, i) => { if (l.type !== "same") acc.push(i); return acc; }, []);
      if (!changed.length) return [{ type: "same", text: "(no changes detected)" }];
      const show = new Set();
      changed.forEach(i => { for (let c = Math.max(0, i - ctx); c <= Math.min(diffLines.length - 1, i + ctx); c++) show.add(c); });
      const result = [];
      let last = -1;
      diffLines.forEach((line, i) => {
        if (!show.has(i)) return;
        if (last >= 0 && i > last + 1) result.push({ type: "hunk", text: "@@ \u2026 @@" });
        result.push(line);
        last = i;
      });
      return result;
    }

    function renderDiff(diffLines) {
      return diffLines.map(({ type, text }) => {
        const prefix = type === "add" ? "+" : type === "remove" ? "-" : " ";
        const cls = `diff-line ${type === "add" ? "diff-add" : type === "remove" ? "diff-remove" : type === "hunk" ? "diff-hunk" : "diff-same"}`;
        return `<div class="${cls}">${escapeHtml(prefix + " " + text)}</div>`;
      }).join("");
    }

    function setStatus(text) { $("status").textContent = text; }
    function escapeHtml(value) {
      return String(value).replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[char]));
    }

    function renderMarkdown(text) {
      // Replace fenced code blocks first to protect them from inline rules
      const blocks = [];
      let s = String(text).replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) => {
        const idx = blocks.length;
        blocks.push(`<pre><code>${escapeHtml(code.replace(/\n$/, ""))}</code></pre>`);
        return `\x00BLOCK${idx}\x00`;
      });
      // Escape remaining HTML
      s = s.replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[char]));
      // Restore code blocks (already escaped inside)
      s = s.replace(/\x00BLOCK(\d+)\x00/g, (_, i) => blocks[parseInt(i)]);
      // Inline code
      s = s.replace(/`([^`\n]+?)`/g, (_, c) => `<code>${escapeHtml(c)}</code>`);
      // Bold and italic
      s = s.replace(/\*\*\*(.+?)\*\*\*/g, "<strong><em>$1</em></strong>");
      s = s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
      s = s.replace(/\*([^*\n]+?)\*/g, "<em>$1</em>");
      // Headers
      s = s.replace(/^### (.+)$/gm, "<h5>$1</h5>");
      s = s.replace(/^## (.+)$/gm, "<h4>$1</h4>");
      s = s.replace(/^# (.+)$/gm, "<h3>$1</h3>");
      // Horizontal rules
      s = s.replace(/^---+$/gm, "<hr>");
      // Lists — collect consecutive list lines into ul/ol
      s = s.replace(/((?:^[ \t]*[-*] .+\n?)+)/gm, match =>
        "<ul>" + match.replace(/^[ \t]*[-*] (.+)$/gm, "<li>$1</li>") + "</ul>");
      s = s.replace(/((?:^[ \t]*\d+\. .+\n?)+)/gm, match =>
        "<ol>" + match.replace(/^[ \t]*\d+\. (.+)$/gm, "<li>$1</li>") + "</ol>");
      // Paragraphs: blank lines → paragraph breaks
      s = s.replace(/\n{2,}/g, "</p><p>");
      s = "<p>" + s + "</p>";
      // Clean up empty paragraphs and paragraphs wrapping block elements
      s = s.replace(/<p>\s*(<(?:h[3-5]|ul|ol|pre|hr)[^>]*>)/g, "$1");
      s = s.replace(/(<\/(?:h[3-5]|ul|ol|pre|hr)>)\s*<\/p>/g, "$1");
      s = s.replace(/<p>\s*<\/p>/g, "");
      // Single newlines → <br> inside paragraphs
      s = s.replace(/([^>])\n([^<])/g, "$1<br>$2");
      return s;
    }

    function highlightCode(value, language) {
      if (language === "python") return highlightWithRules(value, pythonRules());
      if (["javascript", "typescript"].includes(language)) return highlightWithRules(value, javascriptRules());
      if (language === "json") return highlightWithRules(value, jsonRules());
      return escapeHtml(value);
    }

    function highlightWithRules(code, rules) {
      let output = "";
      let index = 0;
      while (index < code.length) {
        let best = null;
        for (const rule of rules) {
          rule.regex.lastIndex = index;
          const match = rule.regex.exec(code);
          if (match && match.index === index) {
            best = { text: match[0], className: rule.className };
            break;
          }
        }
        if (best) {
          output += `<span class="${best.className}">${escapeHtml(best.text)}</span>`;
          index += best.text.length;
        } else {
          output += escapeHtml(code[index]);
          index += 1;
        }
      }
      return output;
    }

    function pythonRules() {
      return [
        { regex: /#[^\n]*/gy, className: "tok-com" },
        { regex: /(?:r|u|f|b|fr|rf|br|rb)?'{3}[\s\S]*?'{3}/giy, className: "tok-str" },
        { regex: /(?:r|u|f|b|fr|rf|br|rb)?"{3}[\s\S]*?"{3}/giy, className: "tok-str" },
        { regex: /(?:r|u|f|b|fr|rf|br|rb)?'(?:\\.|[^'\\])*'/giy, className: "tok-str" },
        { regex: /(?:r|u|f|b|fr|rf|br|rb)?"(?:\\.|[^"\\])*"/giy, className: "tok-str" },
        { regex: /\b(def|class|return|if|elif|else|for|while|try|except|finally|with|as|import|from|pass|raise|True|False|None|in|is|and|or|not)\b/gy, className: "tok-key" },
        { regex: /\b[0-9]+(?:\.[0-9]+)?\b/gy, className: "tok-num" }
      ];
    }

    function javascriptRules() {
      return [
        { regex: /\/\/[^\n]*/gy, className: "tok-com" },
        { regex: /\/\*[\s\S]*?\*\//gy, className: "tok-com" },
        { regex: /'(?:\\.|[^'\\])*'/gy, className: "tok-str" },
        { regex: /"(?:\\.|[^"\\])*"/gy, className: "tok-str" },
        { regex: /`(?:\\.|[^`\\])*`/gy, className: "tok-str" },
        { regex: /\b(function|const|let|var|return|if|else|for|while|try|catch|finally|await|async|import|from|export|class|new|true|false|null|undefined)\b/gy, className: "tok-key" },
        { regex: /\b[0-9]+(?:\.[0-9]+)?\b/gy, className: "tok-num" }
      ];
    }

    function jsonRules() {
      return [
        { regex: /"(?:\\.|[^"\\])*"(?=\s*:)/gy, className: "tok-key" },
        { regex: /"(?:\\.|[^"\\])*"/gy, className: "tok-str" },
        { regex: /\b-?[0-9]+(?:\.[0-9]+)?\b/gy, className: "tok-num" },
        { regex: /\b(true|false|null)\b/gy, className: "tok-key" }
      ];
    }

    document.querySelectorAll(".activity .icon").forEach(btn => btn.addEventListener("click", () => setSideView(btn.dataset.view)));
    document.querySelectorAll(".modebar button").forEach(btn => btn.addEventListener("click", () => {
      state.mode = btn.dataset.mode;
      document.querySelectorAll(".modebar button").forEach(item => item.classList.toggle("active", item === btn));
      updateAgentComposer();
    }));
    document.querySelectorAll(".panel-tabs button").forEach(btn => btn.addEventListener("click", () => loadPanel(btn.dataset.panel)));
    $("send").addEventListener("click", sendMessage);
    $("workspaceForm").addEventListener("submit", switchWorkspace);
    $("prompt").addEventListener("keydown", event => {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === "Enter" && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        if (!event.repeat) sendMessage();
      } else window.composerHistory?.recall(event);
    });
        document.addEventListener("keydown", event => {
            if (!(event.metaKey || event.ctrlKey)) return;
            const key = event.key.toLowerCase();
            if (key === "o") {
                event.preventDefault();
                $("workspacePath").focus();
            } else if (key === "e") {
                event.preventDefault();
                openCurrentFileInEditor();
            } else if (key === "r") {
                event.preventDefault();
                loadPanel("diagnostics");
            } else if (key === "enter" && document.activeElement !== $("prompt")) {
                event.preventDefault();
                sendMessage();
            }
        });

        renderRecentWorkspaces();

    window.baseLoadWorkspace = loadWorkspace;
    window.initialWorkspaceLoad = loadWorkspace().catch(err => {
      $("editor").textContent = String(err);
      setStatus("Error");
    });
  </script>
  <script src="/static/vendor/monaco/vs/loader.js"></script>
  <script src="/static/ide.js"></script>
  <script src="/static/providers.js"></script>
  <script src="/static/projects.js"></script>
  <script src="/static/mcp.js"></script>
  <script src="/static/labs.js"></script>
  <script src="/static/composer.js"></script>
  <script src="/static/tasks.js"></script>
</body>
</html>
"""
