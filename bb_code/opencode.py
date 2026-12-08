"""Discovery for the pinned OpenCode v1 HTTP adapter.

The lildax v2 preview is a different protocol and is deliberately not selected.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from typing import Any

SUPPORTED_VERSION = "1.2.27"


def find_binary() -> str:
    explicit = os.getenv("BB_CODE_OPENCODE_BIN")
    if explicit:
        return str(Path(explicit).expanduser())
    bundled = Path.home() / ".bb-code/opencode/node_modules/.bin/opencode"
    return str(bundled) if bundled.exists() else shutil.which("opencode") or ""


def check_binary(binary: str) -> str:
    if not binary:
        raise ValueError("Install the agent runtime with bcode --cli -- opencode install.")
    try:
        result = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not run OpenCode. Run bcode --cli -- opencode install or set BB_CODE_OPENCODE_BIN.") from exc
    version = result.stdout.strip()
    if version != SUPPORTED_VERSION:
        raise ValueError(f"This adapter requires OpenCode {SUPPORTED_VERSION}; found {version!r}. Run bcode --cli -- opencode install.")
    return version


def opencode_status() -> dict[str, Any]:
    binary = find_binary()
    result: dict[str, Any] = {"installed": bool(binary), "binary": binary, "version": None,
                              "ready": False, "error": None, "daemon_running": False,
                              "daemon_url": "Private loopback server per run"}
    try:
        result["version"] = check_binary(binary)
        result["ready"] = True
    except ValueError as exc:
        result["error"] = str(exc)
    return result


def install_runtime(prefix: Path | None = None) -> Path:
    """Install only the adapter's pinned runtime; never replace global OpenCode."""
    npm = shutil.which("npm")
    if not npm:
        raise ValueError("Node.js and npm are required to install the agent runtime.")
    target = (prefix or Path.home() / ".bb-code/opencode").expanduser().resolve()
    subprocess.run([npm, "install", "--prefix", str(target), "--no-audit", "--no-fund",
                    "opencode-ai@" + SUPPORTED_VERSION], check=True)
    binary = target / "node_modules/.bin/opencode"
    check_binary(str(binary))
    return binary
