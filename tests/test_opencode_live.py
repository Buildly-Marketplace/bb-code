"""Opt-in real GPU/model test; never sends the user's repository to a model.

BB_CODE_LIVE_OLLAMA=http://alderaan.home:11434 pytest -q tests/test_opencode_live.py
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import time

import pytest

from bb_code.opencode_runner import OpenCodeRunner, git
from bb_code.settings import AgentSettings


@pytest.mark.skipif(not os.getenv("BB_CODE_LIVE_OLLAMA"), reason="Set BB_CODE_LIVE_OLLAMA to run real-model integration")
def test_local_agent_fixes_fixture_with_approved_tools(tmp_path: Path):
    root = tmp_path / "fixture"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "bb-code smoke test")
    git(root, "config", "user.email", "smoke@localhost")
    (root / ".gitignore").write_text(".bb/\n__pycache__/\n")
    original = "def add(a, b):\n    return a - b\n"
    (root / "calculator.py").write_text(original)
    (root / "test_calculator.py").write_text(
        "import unittest\nfrom calculator import add\nclass Tests(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "fixture")
    runner = OpenCodeRunner(root / ".bb/runs.json")
    try:
        run = runner.start(root,
            "First run python3 -m unittest -v to observe the failing test. Then fix the addition bug in calculator.py. Read the file, edit only calculator.py, "
            "then run python3 -m unittest -v and report the actual result. Do not commit.",
            AgentSettings(ollama_url=os.environ["BB_CODE_LIVE_OLLAMA"],
                          model=os.getenv("BB_CODE_LIVE_MODEL", "qwen2.5-coder:14b")))
        seen = set()
        approved = set()
        deadline = time.monotonic() + 420
        while time.monotonic() < deadline:
            result = runner.store.get_run(run["id"])
            for request in result["details"].get("permissions", []):
                if request["id"] in seen:
                    continue
                patterns = request.get("patterns", [])
                edit = request.get("permission") == "edit" and patterns == ["calculator.py"]
                shell = request.get("permission") == "bash" and patterns == ["python3 -m unittest -v"]
                runner.reply(run["id"], request["id"], "once" if edit or shell else "reject")
                if edit or shell:
                    approved.add(request["permission"])
                seen.add(request["id"])
            if result["status"] in {"completed", "needs_review", "failed", "cancelled"}:
                break
            time.sleep(.5)
        assert result["status"] == "completed", result["summary"]
        assert approved == {"edit", "bash"}
        assert result["files_changed"] == ["calculator.py"]
        assert result["details"]["tool_errors"] == 0
        assert result["details"]["recovered_tool_errors"] >= 1
        check = subprocess.run(["python3", "-m", "unittest", "-v"],
            cwd=result["details"]["worktree"], capture_output=True, text=True, timeout=30)
        assert check.returncode == 0, check.stderr
        assert (root / "calculator.py").read_text() == original
    finally:
        runner.close()
