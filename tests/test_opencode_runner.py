from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer

import pytest
import requests

from bb_code.opencode_runner import OpenCodeRunner, collect_diff, git, snapshot, close_runner

PREPARE_MODEL_METHOD = OpenCodeRunner._prepare_model
from bb_code.run_panel import get_run_panel, cancel_run
from bb_code.settings import AgentSettings
from bb_code.web_ui import WorkspaceSession, _make_handler


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@localhost")
    (root / "calculator.py").write_text("def add(a, b):\n    return a - b\n")
    (root / ".gitignore").write_text(".bb/\n*.secret\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "fixture")
    return root


@pytest.fixture
def fake_binary(tmp_path, monkeypatch):
    """A real subprocess/HTTP peer: exercise auth, approval, edits and teardown."""
    binary = tmp_path / "opencode"
    binary.write_text('''#!/usr/bin/env python3
import base64, json, os, sys, time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
if "--version" in sys.argv:
    print("1.2.27"); sys.exit()
port=int(sys.argv[sys.argv.index("--port")+1])
state={"sent":False,"approved":False,"aborted":False,"task":""}
def record(value):
    with open(Path.cwd().parent/"protocol.jsonl","a") as f: f.write(json.dumps(value)+"\\n")
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self, status, data=None):
        body=json.dumps(data).encode() if data is not None else b""
        self.send_response(status);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
    def handle_request(self):
        expected="Basic "+base64.b64encode(("opencode:"+os.environ["OPENCODE_SERVER_PASSWORD"]).encode()).decode()
        if self.headers.get("Authorization")!=expected:return self.send(401,{})
        body=json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
        record([self.command,self.path,body])
        if self.path=="/global/health":return self.send(200,{"healthy":True,"version":"1.2.27"})
        if self.path=="/session":return self.send(200,{"id":"ses_test"})
        if self.path.endswith("/prompt_async"):
            state["prompts"]=state.get("prompts",0)+1;state["stale"]=state["prompts"]>1;state["length_mode"]=state.get("length_mode") or ("always" if body["parts"][0]["text"]=="Implement length-always" else "once" if body["parts"][0]["text"]=="Implement length-once" else body["parts"][0]["text"].removeprefix("Implement ") if body["parts"][0]["text"].startswith(("Implement stream-","Implement empty-")) else None);state["sent"]=True;state["task"]=body["parts"][0]["text"];state["agent"]=body.get("agent");state["percentage"]=state.get("percentage") or state["task"].startswith("Review fixture reuse percentage");state["answers"]=state.get("answers",0)+(state["agent"]=="bb-answer");state["review"]=state["task"].startswith("Review fixture") or state["agent"]=="bb-answer";return self.send(204)
        if self.path=="/permission":
            p=[{"id":"per_edit","sessionID":"ses_test","permission":"edit","patterns":["calculator.py"],"metadata":{"diff":"<script>bad()</script>"}}] if state["sent"] and not state["approved"] and state["task"]!="fail" and not state.get("review") else []
            return self.send(200,p)
        if self.path=="/permission/per_edit/reply":
            state["approved"]=True
            if body["reply"]=="once":Path("calculator.py").write_text("def add(a, b):\\n    return a + b\\n")
            return self.send(204)
        if self.path=="/session/status":return self.send(200,{"ses_test":{"type":"idle" if state["approved"] or state["task"]=="fail" or state.get("review") else "busy"}})
        if self.path.endswith("/message"):
            info={"role":"assistant","time":{}}
            if state["task"]=="fail":info.update(error={"message":"model failed"},time={"completed":1})
            if state.get("review"):
                info.update(finish="stop",time={"completed":1})
                text="The modern runtime is a rewrite; retained legacy code is reference only." if state["agent"]=="bb-answer" else "Let me continue exploring the repository:"
                if state.get("percentage") and state["agent"]=="bb-answer" and state["answers"]==1:text="No measured code reuse. Approximately 5% is reused. Exact percentage requires comparison."
                parts=[{"type":"text","text":text}]
                if state["agent"]!="bb-answer":parts.append({"type":"tool","callID":"missing-path","tool":"read","state":{"status":"error","input":{"filePath":"modern/settings.py"},"error":"Error: File not found: modern/settings.py"}})
                return self.send(200,[{"info":info,"parts":parts}])
            if state["task"]=="Implement printed calls":state["printed"]=True
            if state["task"]=="Implement promise":state["promise"]=True
            if state.get("promise") and state["approved"]:
                info.update(id="msg_"+str(state["prompts"]),finish="stop",time={"completed":1})
                return self.send(200,[{"info":info,"parts":[{"type":"text","text":"I’ll proceed with implementing the project."}]}])
            if state.get("printed") and state["approved"]:
                info.update(id="msg_"+str(state["prompts"]),finish="stop",time={"completed":1})
                return self.send(200,[{"info":info,"parts":[{"type":"text","text":json.dumps([{"name":"bash","arguments":{"command":"pwd"}}])}]}])
            if state.get("length_mode") and state.get("stale"):
                state["stale"]=False
                return self.send(200,[{"info":{"id":"msg_"+str(state["prompts"]-1),"role":"assistant","finish":"length","time":{"completed":1}},"parts":[]}])
            if state["approved"]:info.update(id="msg_"+str(state.get("prompts",1)),finish="length" if state.get("length_mode") and (state["length_mode"] in ("always","stream-always","empty-always") or state.get("prompts")==1) else "stop",time={"completed":1})
            if str(state.get("length_mode","")).startswith("stream-") and info.get("finish")=="length":info["error"]={"name":"UnknownError","data":{"message":"Error: SSE read timed out"}}
            if str(state.get("length_mode","")).startswith("empty-") and info.get("finish")=="length":
                info["finish"]="stop"
                return self.send(200,[{"info":info,"parts":[]}])
            return self.send(200,[{"info":info,"parts":[{"type":"text","text":"Fixed addition" if state["approved"] else "Inspecting"}]}])
        if self.path.endswith("/abort"):state["aborted"]=True;return self.send(204)
        return self.send(404,{})
    do_GET=handle_request
    do_POST=handle_request
ThreadingHTTPServer(("127.0.0.1",port),Handler).serve_forever()
''')
    binary.chmod(0o755)
    monkeypatch.setenv("BB_CODE_OPENCODE_BIN", str(binary))
    monkeypatch.setattr(OpenCodeRunner, "_prepare_model", lambda self, settings, config, directory, control: config)
    return binary


@pytest.fixture
def runner(repo, fake_binary):
    instance = OpenCodeRunner(repo / ".bb/runs.json")
    yield instance
    instance.close()


def wait_for(runner, run_id, predicate, timeout=12):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        run = runner.store.get_run(run_id)
        if predicate(run):
            return run
        time.sleep(.05)
    pytest.fail(f"Timed out: {runner.store.get_run(run_id)}")


def test_snapshot_preserves_dirty_files_and_index(repo, tmp_path):
    (repo / "calculator.py").write_text("staged\n")
    git(repo, "add", "calculator.py")
    (repo / "calculator.py").write_text("unstaged\n")
    (repo / "new.py").write_text("new\n")
    (repo / "key.secret").write_text("ignored\n")
    before = git(repo, "diff", "--cached")
    tree = tmp_path / "run/worktree"
    baseline = snapshot(repo, tree)
    assert (tree / "calculator.py").read_text() == "unstaged\n"
    assert (tree / "new.py").read_text() == "new\n"
    assert not (tree / "key.secret").exists()
    assert git(repo, "diff", "--cached") == before
    (tree / "calculator.py").write_text("fixed\n")
    (tree / "added.py").write_text("added\n")
    files, diff = collect_diff(tree, baseline)
    assert files == ["added.py", "calculator.py"]
    assert "+fixed" in diff and "-unstaged" in diff
    assert (repo / "calculator.py").read_text() == "unstaged\n"


def test_real_http_lifecycle_approval_and_diff(runner, repo):
    run = runner.start(repo, "fix", AgentSettings())
    waiting = wait_for(runner, run["id"], lambda r: bool(r["details"].get("permissions")))
    assert waiting["details"]["output"] == "Inspecting"
    with pytest.raises(ValueError):
        runner.reply(run["id"], "per_wrong", "once")
    with pytest.raises(ValueError):
        runner.start(repo, "second", AgentSettings())
    runner.reply(run["id"], "per_edit", "once")
    result = wait_for(runner, run["id"], lambda r: r["status"] == "completed")
    assert result["finished_at"]
    assert result["files_changed"] == ["calculator.py"]
    assert "return a + b" in result["details"]["diff"]
    assert (repo / "calculator.py").read_text().endswith("return a - b\n")
    events = [json.loads(line) for line in (Path(result["details"]["worktree"]).parent / "protocol.jsonl").read_text().splitlines()]
    create = next(e[2] for e in events if e[:2] == ["POST", "/session"])
    assert {"permission":"*", "pattern":"*", "action":"ask"} in create["permission"]
    assert any(e[1].endswith("/abort") for e in events)
    persisted = json.loads((repo / ".bb/runs.json").read_text())["runs"][run["id"]]
    assert persisted["status"] == "completed"
    assert "password" not in json.dumps(persisted)


def test_rejected_edit_does_not_change_file(runner, repo):
    run = runner.start(repo, "fix", AgentSettings())
    wait_for(runner, run["id"], lambda r: bool(r["details"].get("permissions")))
    runner.reply(run["id"], "per_edit", "reject")
    result = wait_for(runner, run["id"], lambda r: r["status"] == "completed")
    assert result["files_changed"] == []


def test_cancel_stops_server_and_preserves_terminal_status(runner, repo):
    run = runner.start(repo, "fix", AgentSettings())
    wait_for(runner, run["id"], lambda r: bool(r["details"].get("permissions")))
    process = runner.active[run["id"]]["proc"]
    before = time.monotonic()
    response = runner.cancel(run["id"])
    assert time.monotonic() - before < .5
    assert response["status"] in {"cancelling", "cancelled"}
    result = wait_for(runner, run["id"], lambda r: r["status"] == "cancelled")
    assert process.poll() is not None
    assert result["status"] == "cancelled"
    assert result["finished_at"]
    assert runner.cancel(run["id"])["status"] == "cancelled"


def test_model_failure_is_not_success(runner, repo):
    run = runner.start(repo, "fail", AgentSettings())
    result = wait_for(runner, run["id"], lambda r: r["status"] == "failed")
    assert "model failed" in result["summary"]


def test_timeout_stops_execution(runner, repo, monkeypatch):
    monkeypatch.setenv("BB_CODE_AGENT_TIMEOUT", "1")
    run = runner.start(repo, "fix", AgentSettings())
    result = wait_for(runner, run["id"], lambda r: r["status"] == "failed")
    assert "timed out" in result["summary"]
    assert not runner.active


def test_manual_bookkeeping_cannot_cancel_agent(runner, repo):
    run = runner.start(repo, "fix", AgentSettings())
    with pytest.raises(ValueError, match="owning UI"):
        cancel_run(repo / ".bb/runs.json", run["id"])


def test_run_store_recovers_terminal_timestamp(tmp_path):
    panel = get_run_panel(tmp_path / "runs.json")
    run = panel.start_run("test", "local")
    panel.complete_run(run["id"], "done")
    assert panel.get_run(run["id"])["finished_at"]


def test_http_start_requires_token_and_cannot_fake_completion(repo, fake_binary):
    session = WorkspaceSession(repo)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(session))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        assert requests.post(base + "/run-panel/runs", json={"task":"fix"}).status_code == 403
        headers = {"X-BB-Code-Token": session.token}
        response = requests.post(base + "/run-panel/runs", json={"task":"fix"}, headers=headers)
        assert response.status_code == 200
        run_id = response.json()["id"]
        assert requests.post(base+f"/run-panel/runs/{run_id}/complete", json={}, headers=headers).status_code == 404
        assert requests.get(base+"/run-panel/clear").status_code == 404
        assert requests.post(base+f"/run-panel/runs/{run_id}/cancel", json={}, headers=headers).json()["status"] in {"cancelling", "cancelled"}
        assert requests.get(base+"/run-panel/runs").json()["runs"][0]["id"] == run_id
    finally:
        server.shutdown()
        server.server_close()
        close_runner(repo)


def test_snapshot_keeps_staged_deletions_and_omits_removed_new_files(repo, tmp_path):
    git(repo, "rm", "calculator.py")
    (repo / "transient.py").write_text("temporary")
    git(repo, "add", "transient.py")
    (repo / "transient.py").unlink()
    tree = tmp_path / "snapshot/worktree"
    snapshot(repo, tree)
    assert not (tree / "calculator.py").exists()
    assert not (tree / "transient.py").exists()


def test_prepare_model_creates_profile_without_changing_source(monkeypatch):
    from bb_code.opencode_runner import prepare_model, runtime_config
    calls = []
    class Response:
        def __init__(self, data): self.data = data
        def raise_for_status(self): pass
        def json(self): return self.data
    def post(url, **kwargs):
        calls.append((url, kwargs))
        return Response({"capabilities":["tools"]} if url.endswith('/show') else {"status":"success"})
    monkeypatch.setattr("bb_code.opencode_runner.requests.post", post)
    settings = AgentSettings(ollama_url="http://alderaan.home:11434", model="qwen3.5:9b")
    original = runtime_config(settings)
    config = prepare_model(settings, original)
    assert calls[1][1]["json"]["from"] == "qwen3.5:9b"
    assert calls[1][1]["json"]["parameters"]["num_ctx"] == 32768
    assert config["model"].startswith("bb-code/bb-code-agent-")
    assert original["model"] == "bb-code/qwen3.5:9b"


def test_unsupported_runtime_fails_before_record_creation(repo, tmp_path, monkeypatch):
    binary = tmp_path / "lildax"
    binary.write_text('#!/bin/sh\necho "lildax vlocal"\n')
    binary.chmod(0o755)
    monkeypatch.setenv("BB_CODE_OPENCODE_BIN", str(binary))
    runner = OpenCodeRunner(repo / ".bb/runs.json")
    try:
        with pytest.raises(ValueError, match="requires OpenCode"):
            runner.start(repo, "test", AgentSettings())
        assert runner.store.list_runs() == []
    finally:
        runner.close()


def test_second_process_owner_cannot_take_over_running_workspace(repo):
    runner = OpenCodeRunner(repo / ".bb/runs.json")
    try:
        with pytest.raises(ValueError, match="Another Buildly Code process"):
            OpenCodeRunner(repo / ".bb/runs.json")
    finally:
        runner.close()


def test_cancel_during_blocked_model_preparation(runner, repo, monkeypatch):
    from http.server import BaseHTTPRequestHandler
    entered = threading.Event()
    release = threading.Event()
    calls = []
    class SlowHandler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            calls.append(self.path)
            entered.set()
            release.wait(10)
            body = json.dumps({"capabilities":["tools"]}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError): pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(OpenCodeRunner, "_prepare_model", PREPARE_MODEL_METHOD)
    try:
        run = runner.start(repo, "fix", AgentSettings(ollama_url=f"http://127.0.0.1:{server.server_port}"))
        assert entered.wait(5)
        proc = runner.active[run["id"]]["proc"]
        before = time.monotonic()
        assert runner.cancel(run["id"])["status"] == "cancelling"
        assert time.monotonic() - before < .5
        result = wait_for(runner, run["id"], lambda r: r["status"] == "cancelled", timeout=5)
        assert proc.poll() is not None
        assert calls == ["/api/show"]
        assert not result["details"].get("session_id")
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_close_keeps_lease_until_worker_finishes(runner, repo):
    run = runner.start(repo, "fix", AgentSettings())
    wait_for(runner, run["id"], lambda r: bool(r["details"].get("permissions")))
    runner.close()
    assert not runner.active
    assert runner.store.get_run(run["id"])["status"] == "cancelled"
    with pytest.raises(ValueError, match="closed"):
        runner.start(repo, "fix", AgentSettings())
    next_runner = OpenCodeRunner(repo / ".bb/runs.json")
    next_runner.close()


def test_chat_and_runs_share_execution_and_cancellation(repo, fake_binary):
    from bb_code.web_ui import chat_with_model
    from bb_code.opencode_runner import get_runner
    try:
        result = chat_with_model(repo, {"mode": "agent", "message": "Fix the calculator"})
        runner = get_runner(repo)
        run_id = result["run"]["id"]
        assert runner.store.get_run(run_id)["label"] == "Fix the calculator"
        wait_for(runner, run_id, lambda r: bool(r["details"].get("permissions")))
        runner.cancel(run_id)
        wait_for(runner, run_id, lambda r: r["status"] == "cancelled")
        assert (repo / "calculator.py").read_text().endswith("return a - b\n")
    finally:
        close_runner(repo)


def test_task_approval_is_explicit_and_does_not_carry_to_next_run(runner, repo):
    run = runner.start(repo, "fix", AgentSettings())
    waiting = wait_for(runner, run['id'], lambda r: bool(r['details'].get('permissions')))
    assert waiting['details']['approval_mode'] == 'ask'
    assert waiting['details']['runtime_checked_at'] >= waiting['details']['activity_at']
    runner.reply(run['id'], '', 'run')
    result = wait_for(runner, run['id'], lambda r: r['status'] == 'completed')
    assert result['details']['approval_mode'] == 'run'
    assert result['files_changed'] == ['calculator.py']
    wait_for(runner, run['id'], lambda r: run['id'] not in runner.active)
    second = runner.start(repo, 'another task', AgentSettings())
    waiting = wait_for(runner, second['id'], lambda r: bool(r['details'].get('permissions')))
    assert waiting['details']['approval_mode'] == 'ask'
    runner.cancel(second['id'])


def test_task_approval_revocation_and_session_filtering(runner, monkeypatch):
    run = runner.store.start_run('test approval', 'opencode', {})
    control = {'api_lock': threading.Lock(), 'stop': threading.Event(), 'session': 'ours'}
    runner.active[run['id']] = control
    calls = []
    def request(control, method, path, **kwargs):
        calls.append((method, path, kwargs))
        if method == 'GET':
            return [{'id':'p1','sessionID':'ours'}, {'id':'p2','sessionID':'other'}]
    monkeypatch.setattr(runner, '_request', request)
    try:
        runner.reply(run['id'], '', 'run')
        assert runner._poll_permissions(run['id'], control) == []
        assert [path for method, path, _ in calls if method == 'POST'] == ['/permission/p1/reply']
        calls.clear()
        runner.reply(run['id'], '', 'ask')
        assert runner._poll_permissions(run['id'], control) == [{'id':'p1','sessionID':'ours'}]
        assert not any(method == 'POST' for method, _, _ in calls)
        control['stop'].set()
        with pytest.raises(ValueError):
            runner.reply(run['id'], '', 'run')
    finally:
        runner.active.pop(run['id'])


def test_snapshot_tracked_files_under_newly_ignored_directory(repo, tmp_path):
    folder = repo / "gladmap/templates/leaflet test/src"
    folder.mkdir(parents=True)
    tracked = folder / "tracked.js"
    tracked.write_text("original\n")
    removed = folder / "removed.js"
    removed.write_text("remove me\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "tracked source")
    with (repo / ".gitignore").open("a") as ignore:
        ignore.write("src/\n")
    tracked.write_text("local edit\n")
    removed.unlink()
    (folder / "private.js").write_text("must stay ignored\n")
    before = git(repo, "diff", "--cached")
    tree = tmp_path / "ignored-source/worktree"
    baseline = snapshot(repo, tree)
    relative = folder.relative_to(repo)
    assert (tree / relative / "tracked.js").read_text() == "local edit\n"
    assert not (tree / relative / "removed.js").exists()
    assert not (tree / relative / "private.js").exists()
    assert git(repo, "diff", "--cached") == before
    (tree / relative / "tracked.js").write_text("agent edit\n")
    (tree / relative / "secret.js").write_text("ignored\n")
    files, patch = collect_diff(tree, baseline)
    assert files == [str(relative / "tracked.js")]
    assert "+agent edit" in patch
    assert tracked.read_text() == "local edit\n"


def test_snapshot_failure_explains_agent_did_not_start(runner, repo, monkeypatch):
    def fail_snapshot(*args):
        raise ValueError("Fixture snapshot failure")
    monkeypatch.setattr("bb_code.opencode_runner.snapshot", fail_snapshot)
    started = runner.start(repo, "review", AgentSettings())
    result = wait_for(runner, started["id"], lambda r: r["status"] == "failed")
    assert "agent did not start" in result["summary"]
    assert "Fixture snapshot failure" in result["summary"]
    assert result["files_changed"] == []
    assert "No agent changes were made" in result["details"]["verification"]


def test_compaction_messages_are_not_task_answers():
    from bb_code.opencode_runner import task_assistants
    task = {"info": {"role": "assistant", "finish": "stop"}, "parts": [{"type": "text", "text": "Actual answer"}]}
    summary = {"info": {"role": "assistant", "summary": True, "mode": "compaction", "finish": "stop"}, "parts": [{"type": "text", "text": "Internal handoff"}]}
    assert task_assistants([{"info": {"role": "user"}}, task, summary]) == [task]
    assert task_assistants([summary]) == []


def test_followup_prompt_includes_prior_run_and_project_handoff(runner, repo):
    (repo / ".bb/project-context.md").write_text("Verified: demo-admin is the workspace owner.")
    previous = runner.store.start_run("Setup", "opencode", {"repository": str(repo), "task": "Set up a demo"})
    runner.store.update_run(previous["id"], status="completed", summary="The demo workspace is ready.")
    run = runner.start(repo, "Did you set up an admin account?", AgentSettings())
    waiting = wait_for(runner, run["id"], lambda r: bool(r["details"].get("permissions")))
    events = [json.loads(line) for line in (Path(waiting["details"]["worktree"]).parent / "protocol.jsonl").read_text().splitlines()]
    prompt = next(event[2] for event in events if event[1].endswith("/prompt_async"))
    assert prompt["parts"][0]["text"] == "Did you set up an admin account?"
    context = prompt["parts"][1]["text"]
    assert "demo-admin is the workspace owner" in context
    assert "The demo workspace is ready" in context
    assert waiting["details"]["context_sources"] == [".bb/project-context.md", "run:" + previous["id"]]
    runner.cancel(run["id"])


def test_review_writes_final_answer_after_inspection_miss(runner, repo):
    run = runner.start(repo, "Review fixture reuse", AgentSettings())
    result = wait_for(runner, run["id"], lambda r: r["status"] in {"completed", "failed", "needs_review"})
    assert result["status"] == "completed", result["summary"]
    assert "modern runtime is a rewrite" in result["summary"]
    assert "Let me continue" not in result["summary"]
    assert result["details"]["phase"] == "answer"
    assert len(result["details"]["inspection_warnings"]) == 1
    events = [json.loads(line) for line in (Path(result["details"]["worktree"]).parent / "protocol.jsonl").read_text().splitlines()]
    prompts = [e[2] for e in events if e[1].endswith("/prompt_async")]
    assert [p["agent"] for p in prompts] == ["bb-code", "bb-answer"]
    assert "File not found" in prompts[1]["parts"][0]["text"]



def test_review_corrects_unmeasured_reuse_percentage(runner, repo):
    run = runner.start(repo, "Review fixture reuse percentage", AgentSettings())
    result = wait_for(runner, run["id"], lambda r: r["status"] in {"completed", "failed", "needs_review"})
    assert result["status"] == "completed", result["summary"]
    assert result["details"]["answer_corrected"]
    assert "5%" not in result["summary"]
    assert "modern runtime is a rewrite" in result["summary"]



@pytest.mark.parametrize("mode,expected,count", [("once", "completed", 1), ("always", "needs_review", 2), ("stream-once", "completed", 1), ("stream-always", "needs_review", 2), ("empty-once", "completed", 1), ("empty-always", "needs_review", 2)])
def test_output_limit_continuation_is_bounded_and_preserves_changes(runner, repo, mode, expected, count):
    run = runner.start(repo, "Implement " + (mode if mode.startswith(("stream-","empty-")) else "length-" + mode), AgentSettings())
    wait_for(runner, run["id"], lambda r: r["details"].get("permissions"))
    runner.reply(run["id"], "per_edit", "once")
    result = wait_for(runner, run["id"], lambda r: r["status"] in {"completed", "failed", "needs_review", "cancelled"})
    assert result["status"] == expected, result["summary"]
    assert result["details"]["empty_continuations" if mode.startswith("empty-") else "stream_continuations" if mode.startswith("stream-") else "length_continuations"] == count
    assert result["files_changed"] == ["calculator.py"]
    assert (repo / "calculator.py").read_text() == "def add(a, b):\n    return a - b\n"
    events = [json.loads(line) for line in (Path(result["details"]["worktree"]).parent / "protocol.jsonl").read_text().splitlines()]
    prompts = [e for e in events if e[1].endswith("/prompt_async")]
    assert len(prompts) == count + 1


def test_printed_calls_are_not_execution(runner, repo):
    run = runner.start(repo, "Implement printed calls", AgentSettings())
    wait_for(runner, run["id"], lambda r: r["details"].get("permissions"))
    runner.reply(run["id"], "per_edit", "once")
    result = wait_for(runner, run["id"], lambda r: r["status"] in {"completed", "failed", "needs_review"})
    assert result["status"] == "needs_review"
    assert result["details"]["printed_call_continuations"] == 2
    assert not result["details"]["tools"]


def test_agent_starts_in_empty_repository(tmp_path, fake_binary):
    root = tmp_path / 'empty'
    root.mkdir()
    git(root, 'init', '-q')
    branch = git(root, 'symbolic-ref', 'HEAD')
    agent = OpenCodeRunner(root / '.bb/runs.json')
    try:
        run = agent.start(root, 'fix', AgentSettings())
        wait_for(agent, run['id'], lambda r: bool(r['details'].get('permissions')))
        agent.reply(run['id'], 'per_edit', 'once')
        result = wait_for(agent, run['id'], lambda r: r['status'] in {'completed','failed'})
        assert result['status'] == 'completed'
        assert result['files_changed'] == ['calculator.py']
        assert 'new file mode' in result['details']['diff']
        assert not (root / 'calculator.py').exists()
        assert git(root, 'symbolic-ref', 'HEAD') == branch
        assert git(root, 'branch', '--list') == b''
        assert not (root / '.git/index').exists()
    finally:
        agent.close()


def test_first_snapshot_preserves_staged_and_ignored_files(tmp_path):
    root = tmp_path / 'new'
    root.mkdir()
    git(root, 'init', '-q')
    (root / '.gitignore').write_text('*.secret\n')
    (root / 'one').write_text('staged')
    git(root, 'add', 'one')
    (root / 'one').write_text('working')
    (root / 'two').write_text('new')
    (root / 'private.secret').write_text('ignored')
    tree = root / '.bb/task/worktree'
    base = snapshot(root, tree)
    assert (tree / 'one').read_text() == 'working'
    assert (tree / 'two').read_text() == 'new'
    assert not (tree / 'private.secret').exists()
    assert not (tree / '.bb').exists()
    assert git(root, 'show', ':one') == b'staged'
    assert git(root, 'branch', '--list') == b''
    assert collect_diff(tree, base) == ([], '')


def test_promise_without_tools_is_incomplete(runner, repo):
    run = runner.start(repo, "Implement promise", AgentSettings())
    wait_for(runner, run["id"], lambda r: r["details"].get("permissions"))
    runner.reply(run["id"], "per_edit", "once")
    result = wait_for(runner, run["id"], lambda r: r["status"] in {"completed", "failed", "needs_review"})
    assert result["status"] == "needs_review"
    assert result["details"]["promised_edit_continuations"] == 2


def test_clarification_is_last_and_brief_retained(runner, repo):
    brief = "Build a project " + "x" * 7800 + " Stop after Phase 1."
    previous = runner.store.start_run("Setup", "opencode", {"repository": str(repo), "task": brief})
    runner.store.update_run(previous["id"], status="completed", summary="Which database?")
    run = runner.start(repo, "SQLite with WAL", AgentSettings())
    waiting = wait_for(runner, run["id"], lambda r: r["details"].get("permissions"))
    events = (Path(waiting["details"]["worktree"]).parent / "protocol.jsonl").read_text().splitlines()
    prompt = next(json.loads(e)[2] for e in events if json.loads(e)[1].endswith("/prompt_async"))
    assert brief in prompt["parts"][1]["text"]
    assert "SQLite with WAL" in prompt["parts"][-1]["text"]
    runner.cancel(run["id"])
