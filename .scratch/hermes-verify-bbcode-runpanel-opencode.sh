#!/usr/bin/env bash
set -euo pipefail

ROOT="/Users/greglind/Projects/Buildly/THEFORGE/bb-code"
PASS=0
FAIL=0

ok() { echo "PASS $1"; PASS=$((PASS+1)); }
bad() { echo "FAIL $1"; FAIL=$((FAIL+1)); }

echo "== Syntax checks =="
for f in "$ROOT/bb_code/opencode.py" "$ROOT/bb_code/run_panel.py" "$ROOT/bb_code/settings.py" "$ROOT/bb_code/web_ui.py"; do
  python3 -m py_compile "$f" && ok "py_compile $f" || bad "py_compile $f"
done

echo
echo "== Static behavior checks =="
grep -q 'opencode_status' "$ROOT/bb_code/opencode.py" && ok "opencode_status defined" || bad "opencode_status defined"
grep -q '_ALLOWED_PROVIDERS = {"opencode"' "$ROOT/bb_code/run_panel.py" && ok "opencode in allowed providers" || bad "opencode in allowed providers"
grep -q 'opencode_url: str = ""' "$ROOT/bb_code/settings.py" && ok "opencode_url field present" || bad "opencode_url field present"
grep -q 'payload\["opencode"\] = opencode_status()' "$ROOT/bb_code/web_ui.py" && ok "opencode status exposed in web settings" || bad "opencode status exposed in web settings"
grep -q '/run-panel/runs' "$ROOT/bb_code/web_ui.py" && ok "run-panel routes present" || bad "run-panel routes present"

echo
echo "== Unit checks: opencode status helper =="
cd "$ROOT"
python3 - <<'PY'
import sys
sys.path.insert(0, "bb_code")
from opencode import opencode_status
status = opencode_status()
assert isinstance(status, dict), "opencode_status must return dict"
assert "installed" in status, "missing installed key"
assert "version" in status, "missing version key"
assert "auth_configured" in status, "missing auth_configured key"
assert "error" in status, "missing error key"
print("opencode_status keys OK")
print(status)
PY

echo
echo "== Unit checks: run panel registry =="
python3 - <<'PY'
import sys
sys.path.insert(0, "bb_code")
from run_panel import start_run, complete_run, fail_run, cancel_run, get_run, list_runs, recent_runs, clear_completed

a = start_run("/tmp/run_state_test.json", "Test A", "opencode", {"cmd":"opencode run edit"})
assert a["status"] == "queued"
assert a["provider"] == "opencode"
assert a["id"]
b = complete_run("/tmp/run_state_test.json", a["id"], "done", ["bb_code/settings.py"])
assert b["status"] == "completed"
assert "bb_code/settings.py" in b["files_changed"]
c = start_run("/tmp/run_state_test.json", "Test C", "buster")
assert c["status"] == "queued"
c2 = cancel_run("/tmp/run_state_test.json", c["id"])
assert c2["status"] == "cancelled"
runs = list_runs("/tmp/run_state_test.json")
assert len(runs) == 2
recent = recent_runs("/tmp/run_state_test.json", limit=10)
assert len(recent) == 2
cleared = clear_completed("/tmp/run_state_test.json")
assert cleared == 1
import json, os
with open("/tmp/run_state_test.json", "r", encoding="utf-8") as fh:
    data = json.load(fh)
assert isinstance(data, dict)
assert "runs" in data
print("run_panel behavior OK")
PY

echo
echo "== Unit checks: settings merge + opencode provider =="
python3 - <<'PY'
import sys, os, tempfile
sys.path.insert(0, "bb_code")
from settings import AgentSettings, save_settings, load_settings, load_settings_dict

with tempfile.TemporaryDirectory() as td:
    root = f"{td}/repo"
    os.makedirs(root, exist_ok=True)
    save_settings(root, AgentSettings(provider="ollama", buildly_mcp_url="http://x/mcp", opencode_url="http://localhost:11434"))
    raw = load_settings_dict(root)
    assert "provider" in raw and raw["provider"] == "ollama"
    assert "buildly_mcp_url" in raw and raw["buildly_mcp_url"] == "http://x/mcp"
    assert "opencode_url" in raw and raw["opencode_url"] == "http://localhost:11434"
    loaded = load_settings(root)
    assert loaded.buildly_mcp_url == "http://x/mcp"
    assert loaded.opencode_url == "http://localhost:11434"
    print("settings merge/opencode provider OK")
PY

echo
echo "PASS=$PASS FAIL=$FAIL"
if [[ "$FAIL" -eq 0 ]]; then exit 0; fi
exit 1
