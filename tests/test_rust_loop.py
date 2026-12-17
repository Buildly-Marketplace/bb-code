import subprocess
from bb_code import focused
from bb_code.agent_results import rust_check_needed


def test_test_must_follow_edit():
    edit = dict(tool="write", state=dict(status="completed", input=dict(filePath="src/lib.rs")))
    def check(command, exit=0):
        return dict(tool="bash", state=dict(status="completed", input=dict(command=command), metadata=dict(exit=exit)))
    assert rust_check_needed([check("cargo test"), edit])
    assert rust_check_needed([edit, check("cargo test", 1)])
    assert rust_check_needed([edit, check("cargo test || true")])
    assert not rust_check_needed([edit, check("/home/dev/.cargo/bin/cargo test --offline --locked")])


def test_repair_rust(tmp_path, monkeypatch):
    def fix(settings, path, code, goal, failure):
        assert "E0502" in failure
        return [dict(old="broken", new="fixed")]
    monkeypatch.setattr(focused, "correction", fix)
    def verify():
        if (tmp_path/"lib.rs").read_text().strip() != "fixed":
            raise subprocess.CalledProcessError(1, ["cargo", "test"], stderr="E0502")
    focused.artifact(None, tmp_path, "lib.rs", "repair", verify, seed="broken")


def test_rust_retries_are_bounded():
    from threading import Event, Lock
    from unittest.mock import Mock
    from bb_code.opencode_runner import OpenCodeRunner
    runner = Mock()
    control = dict(api_lock=Lock(), stop=Event(), answer_phase=False)
    def retry():
        return OpenCodeRunner._continue_response(runner, "id", control, "sid", dict(model="bb-code/test"), "rust_test")
    assert retry() and retry() and not retry()
    assert runner._request.call_count == control["rust_test_continuations"] == 2
    assert "cargo test" in runner._request.call_args.kwargs["json"]["parts"][0]["text"]


def test_buffered_local_response(monkeypatch):
    from unittest.mock import MagicMock
    from bb_code.settings import AgentSettings
    post = MagicMock()
    reply = post.return_value.__enter__.return_value
    reply.iter_lines.return_value = [b'{"done":true,"message":{"content":"fn main() {}"}}']
    monkeypatch.setenv("BB_CODE_BUFFER_OLLAMA", "1")
    monkeypatch.setattr(focused.requests, "post", post)
    monkeypatch.setattr(focused.usage, "record", lambda *a, **kw: None)
    assert focused.generate(AgentSettings(), "rust").strip() == "fn main() {}"
    assert post.call_args.kwargs["json"]["stream"] is False


def test_invalid_anchor_preserves_compiler_feedback(tmp_path, monkeypatch):
    def bad_edit(*args):
        raise ValueError("invalid anchor")
    def regenerate(settings, prompt, *args):
        assert "E0308" in prompt and "broken" in prompt
        return "good"
    def verify():
        if (tmp_path / "lib.rs").read_text().strip() != "good":
            raise ValueError("E0308")
    monkeypatch.setattr(focused, "correction", bad_edit)
    monkeypatch.setattr(focused, "generate", regenerate)
    focused.artifact(None, tmp_path, "lib.rs", "fix", verify, retries=3, seed="broken")
