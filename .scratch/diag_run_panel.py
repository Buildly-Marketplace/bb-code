import sys, os
sys.path.insert(0, "/Users/greglind/Projects/Buildly/THEFORGE/bb-code")
from bb_code.run_panel import start_run, complete_run, cancel_run, get_run, list_runs, recent_runs, clear_completed

db = "/tmp/diag_run_state.json"
a = start_run(db, "Test A", "opencode", {"cmd":"opencode run edit"})
print("A:", a)
print("A id truthy:", bool(a.get("id")))
print("A status:", repr(a.get("status")))
print("A provider:", repr(a.get("provider")))
assert a["status"] == "queued"
assert a["provider"] == "opencode"
assert a["id"]
b = complete_run(db, a["id"], "done", ["bb_code/settings.py"])
print("B:", b)
assert b["status"] == "completed"
assert "bb_code/settings.py" in b.get("files_changed", [])
c = start_run(db, "Test C", "buster")
print("C:", c)
c2 = cancel_run(db, c["id"])
print("C2:", c2)
runs = list_runs(db)
print("RUNS:", runs)
recent = recent_runs(db, limit=10)
print("RECENT:", recent)
cleared = clear_completed(db)
print("CLEARED:", cleared)
print("OK")
