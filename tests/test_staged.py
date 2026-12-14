import sys

import pytest

from bb_code import staged


@pytest.fixture(autouse=True)
def state_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("BB_CODE_STATE_DIR", str(tmp_path))


def test_staged_repair_and_remote(tmp_path, monkeypatch):
    src = tmp_path / "source"
    src.mkdir()
    git = staged.git
    git(src, "init", "-b", "main")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Tester")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Tester")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    (src / "app.py").write_text("value=1\n")
    (src / "test_old.py").write_text(
        "from app import value\ndef test_old():assert value==1\n"
    )
    git(src, "add", ".")
    git(src, "commit", "-m", "initial")
    (src / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    git(src, "add", ".")
    git(src, "commit", "-m", "ignore caches")
    folder = tmp_path / "private"
    folder.mkdir()
    monkeypatch.setattr(staged.tempfile, "mkdtemp", lambda **kwargs: str(folder))
    steps = [
        {"title": "Add " + x, "goal": "Expose " + x, "files": "app.py"}
        for x in ["a", "b", "c"]
    ]

    def edits(x):
        return [
            {"path": x + ".py", "old": "", "new": "number=2"},
            {
                "path": "test_" + x + ".py",
                "old": "",
                "new": f"from {x} import number\ndef test_{x}():assert number==2",
            },
        ]

    replies = iter(
        [
            steps,
            [{"path": "app.py", "old": "value=1", "new": "value=0"}, edits("a")[1]],
            *map(edits, "abc"),
        ]
    )
    monkeypatch.setattr(staged, "ask", lambda *args: next(replies))
    staged.execute(
        src, ".", "Add modules", sys.executable + " -m pytest -q", staged_settings()
    )
    repo = folder / "candidate"
    assert git(repo, "rev-list", "--count", "main..HEAD") == "3"
    assert (repo / "app.py").read_text() == "value=1\n"
    assert not (src / "a.py").exists()
    remote = tmp_path / "remote.git"
    git(src, "clone", "--bare", str(src), str(remote))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{remote}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/example/project.git")
    gh = tmp_path / "gh"
    gh.write_text(
        '#!/bin/sh\necho "$@" >> "'
        + str(tmp_path / "calls")
        + '"\necho https://example.test/pr/1\n'
    )
    gh.chmod(0o755)
    import os

    monkeypatch.setenv("PATH", str(tmp_path) + ":" + os.environ["PATH"])
    staged.publish(repo, "example/project", "main", 42, False)
    assert not (tmp_path / "calls").exists()
    staged.publish(repo, "example/project", "main", 42, True, True)
    assert git(remote, "rev-parse", git(repo, "branch", "--show-current")) == git(
        repo, "rev-parse", "HEAD"
    )
    calls = (tmp_path / "calls").read_text()
    assert (
        "pr create --draft" in calls
        and "Refs #42" in calls
        and "issue comment 42" in calls
    )
    (repo / "app.py").write_text("changed")
    with pytest.raises(ValueError):
        staged.publish(repo, "example/project", "main", 42, True)


def staged_settings():
    from bb_code.settings import AgentSettings

    return AgentSettings()


@pytest.mark.parametrize("name", ["../outside", ".git/config", "test_old.py"])
def test_protected_paths(tmp_path, name):
    with pytest.raises(ValueError):
        staged.apply(
            tmp_path,
            [{"path": name, "old": "", "new": "bad"}],
            {tmp_path / "test_old.py"},
        )


def test_pytest_gate_detects_disappearing_tests(tmp_path):
    original = tmp_path / "test_original.py"
    original.write_text("def test_existing(): assert True\n")
    command = sys.executable + " -m pytest -q"
    previous = staged.check(tmp_path, command)
    original.write_text(
        "def test_other(): assert True\ndef test_added(): assert True\n"
    )
    with pytest.raises(ValueError, match="Preserve every"):
        staged.check(tmp_path, command, previous)


def test_staged_append_and_rewrite_limits(tmp_path):
    source = tmp_path / "module.py"
    source.write_text("def existing(): return 42\n")
    staged.apply(
        tmp_path,
        [{"path": "module.py", "old": "<APPEND>", "new": "def added(): return 1\n"}],
        set(),
    )
    assert "existing()" in source.read_text()
    with pytest.raises(ValueError, match="large replacements"):
        staged.apply(
            tmp_path,
            [{"path": "module.py", "old": source.read_text(), "new": "pass"}],
            set(),
        )


def test_symbol_edits(tmp_path):
    target = tmp_path / "module.py"
    target.write_text("class A:\n    def old(self): return 0\n\ndef end(): pass\n")
    staged.apply(
        tmp_path,
        [
            {
                "path": "module.py",
                "old": "<DEF:A.old>",
                "new": "    def old(self): return 1",
            },
            {"path": "module.py", "old": "<BEFORE:end>", "new": "value = 2"},
        ],
        set(),
    )
    assert "return 1\n\nvalue = 2\ndef end" in target.read_text()
    with pytest.raises(ValueError):
        staged.anchored(target.read_text(), "<DEF:missing>")


def test_split_resume(tmp_path, monkeypatch):
    from pathlib import Path

    git = staged.git
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-b", "main")
    git(source, "config", "user.name", "Test")
    git(source, "config", "user.email", "test@example.org")
    (source / "origin.py").write_text("a=0")
    git(source, "add", ".")
    git(source, "commit", "-m", "base")
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.org")

    def step(x):
        return {"title": x, "goal": x, "files": "origin.py"}

    def success(x):
        return [{"path": n + x + ".py", "old": "", "new": "a=1"} for n in ["", "test_"]]

    answers = iter(
        [
            [step(x) for x in "abc"],
            success("a"),
            [],
            [],
            [],
            [step("b1"), step("b2")],
            success("b1"),
            success("b2"),
            success("c"),
        ]
    )
    monkeypatch.setattr(staged, "ask", lambda *args: next(answers))
    monkeypatch.setattr(staged, "check", lambda *args: None)
    events = []

    def interrupt(message):
        events.append(message)
        if message.startswith("Step 2/3"):
            raise InterruptedError

    args = (source, ".", "example", "check", staged_settings())
    with pytest.raises(InterruptedError):
        staged.execute(*args, notify=interrupt)
    candidate = Path(events[0].split("Candidate ")[1].rsplit(" at ", 1)[0])
    (candidate / "dirty.py").write_text("untested")
    new = staged.execute(*args, resume=candidate)
    assert not (new / "dirty.py").exists()
    assert (candidate / "dirty.py").exists()
    assert git(new, "rev-list", "--count", "HEAD") == "5"


def test_desktop_requires_consent(tmp_path):
    from bb_code.staged_ui import StagedPanel

    panel = StagedPanel(tmp_path / "states")
    assert panel.status(tmp_path) == {}
    with pytest.raises(ValueError, match="trusted"):
        panel.handle(tmp_path, {"action": "start"}, staged_settings())


def test_template_retry_isolated(tmp_path, monkeypatch):
    from bb_code import focused

    output = iter(["list", "list form detail"])
    monkeypatch.setattr(focused, "generate", lambda *a: next(output))
    target = tmp_path / "view.html"
    focused.artifact(
        staged_settings(),
        tmp_path,
        "view.html",
        "list and edit",
        lambda: focused.require_fragments(target, ["list", "form", "detail"]),
    )
    assert target.read_text() == "list form detail"


def test_stream_does_not_accept_partial_results(monkeypatch):
    from bb_code import focused

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_lines(self, **kw):
            yield b'{"message":{"content":"partial"}}'

    monkeypatch.setattr(focused.requests, "post", lambda *a, **kw: Reply())
    with pytest.raises(ValueError, match="Incomplete stream"):
        focused.generate(staged_settings(), "task")


def test_desktop_pause_and_progress(tmp_path, monkeypatch):
    import threading

    from bb_code import staged_ui

    root = tmp_path / "project"
    python = root / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    panel = staged_ui.StagedPanel(tmp_path / "control")
    start = threading.Event()
    end = threading.Event()

    def worker(*args, notify, **kwargs):
        notify("Step 1/3 Build")
        start.set()
        panel.stop.wait(5)
        try:
            notify("Testing")
        finally:
            end.set()

    monkeypatch.setattr(staged_ui, "execute", worker)
    panel.handle(
        root, {"action": "start", "trusted": True, "task": "test"}, staged_settings()
    )
    assert start.wait(5)
    assert panel.status(root)["step"] == "Step 1/3 Build"
    panel.handle(root, {"action": "pause"}, staged_settings())
    assert end.wait(5)
    for _ in range(100):
        if not panel.status(root)["active"]:
            break
        threading.Event().wait(0.01)
    assert panel.status(root)["status"] == "paused"


def test_reject_django_mass_assignment():
    with pytest.raises(ValueError, match="explicit field list"):
        staged.validate_forms(
            [{"new": "Form = modelform_factory(Grant,fields='__all__')"}]
        )
    staged.validate_forms([{"new": "Form = modelform_factory(Grant,fields=['title'])"}])


def test_repair_preserves_unrelated_code(tmp_path, monkeypatch):
    from bb_code.focused import artifact

    target = tmp_path / "example.py"

    def verify():
        if "answer=42" not in target.read_text():
            raise ValueError("Wrong answer")

    monkeypatch.setattr(
        staged,
        "ask",
        lambda *a: [{"path": "example.py", "old": "answer=0", "new": "answer=42"}],
    )
    artifact(
        staged_settings(),
        tmp_path,
        "example.py",
        "Produce answer",
        verify,
        seed="keep=1\nanswer=0\n",
    )
    assert target.read_text() == "keep=1\nanswer=42\n"


def test_repair_blocks_foreign_files(monkeypatch):
    from bb_code.focused import correction

    monkeypatch.setattr(
        staged, "ask", lambda *a: [{"path": "other.py", "old": "a", "new": "b"}]
    )
    with pytest.raises(ValueError):
        correction(staged_settings(), "app.py", "a", "fix", "broken")


def test_staged_uses_targeted_repair_after_regression(tmp_path, monkeypatch):
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.org")
    staged.git(tmp_path, "init", "-b", "main")
    (tmp_path / "base.py").write_text("v=1")
    staged.git(tmp_path, "add", "base.py")
    staged.git(tmp_path, "commit", "-m", "initial")
    monkeypatch.setenv("BB_CODE_STATE_DIR", str(tmp_path.parent / "test-run-state"))

    def edits(x):
        return [
            {"path": x + ".py", "old": "", "new": "v=0"},
            {"path": "test_" + x + ".py", "old": "", "new": "assert True"},
        ]

    answers = iter(
        [
            [{"title": x, "goal": x, "files": "base.py"} for x in "abc"],
            edits("a"),
            [{"path": "a.py", "old": "v=0", "new": "v=1"}],
            edits("b"),
            edits("c"),
        ]
    )
    monkeypatch.setattr(staged, "ask", lambda *a: next(answers))

    def check(root, *args):
        if (root / "a.py").exists() and (root / "a.py").read_text() == "v=0":
            raise ValueError("a.py failed")

    monkeypatch.setattr(staged, "check", check)
    events = []
    repo = staged.execute(
        tmp_path, ".", "repair", "check", staged_settings(), notify=events.append
    )
    assert "Repairing a.py" in events
    assert (repo / "a.py").read_text() == "v=1"


def test_append_repair_cannot_change_existing_source(tmp_path, monkeypatch):
    from bb_code import focused

    target = tmp_path / "model.py"
    target.write_text("old=0\n")
    monkeypatch.setattr(focused, "generate", lambda *a: "new=0\n")
    monkeypatch.setattr(
        staged, "ask", lambda *a: [{"path": "model.py", "old": "new=0", "new": "new=1"}]
    )

    def verify():
        if "new=1" not in target.read_text():
            raise ValueError("Incorrect value")

    focused.artifact(
        staged_settings(), tmp_path, "model.py", "add new", verify, append=True
    )
    assert target.read_text() == "old=0\n\nnew=1\n"


def test_class_selection_excludes_repeated_existing_models():
    from bb_code.focused import selected_classes

    code = "class Grant: pass\nclass Child: pass\nclass Parent: pass\n"
    assert (
        selected_classes(code, ["Parent", "Child"])
        == "class Parent: pass\n\nclass Child: pass\n"
    )
    with pytest.raises(ValueError):
        selected_classes(code, ["Absent"])
