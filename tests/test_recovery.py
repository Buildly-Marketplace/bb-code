from types import SimpleNamespace

import pytest
from bb_code import recovery


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(
        recovery, "resolve_settings", lambda _: SimpleNamespace(provider="ollama")
    )


def test_retry_final_failure_preserves_original(tmp_path, monkeypatch, local):
    target = tmp_path / "lib.rs"
    target.write_text("end")
    calls = []

    def generate(*args, **kwargs):
        assert target.read_text() == "end"
        calls.append(args[1])
        return "good" if len(calls) > 1 else "bad"

    def check(root, cmd, name):
        if name == "--all" and "bad" in target.read_text():
            raise ValueError("failed integration")

    monkeypatch.setattr(recovery.focused, "generate", generate)
    monkeypatch.setattr(recovery, "check_step", check)
    recovery.recover(
        tmp_path,
        [dict(name="first", path="lib.rs", before="end", goal="test")],
        ["verify"],
    )
    assert "failed integration" in calls[1]
    assert target.read_text() == "good\nend"


def test_compiler_alias_rechecked(tmp_path, monkeypatch, local):
    (tmp_path / "peer.rs").write_text("use randlib::fill as random;")
    calls = []

    def check(root, cmd, name):
        calls.append(name)
        if "as random" not in (root / "lib.rs").read_text():
            raise ValueError("unresolved import `randlib::random`")

    monkeypatch.setattr(
        recovery.focused, "generate", lambda *a, **kw: "use randlib::random;"
    )
    monkeypatch.setattr(recovery, "check_step", check)
    recovery.recover(
        tmp_path, [dict(name="rand", path="lib.rs", goal="test")], ["verify"]
    )
    assert calls == ["rand", "rand", "--all"]


def test_rollback_repeated_failure(tmp_path, monkeypatch, local):
    target = tmp_path / "a.rs"
    target.write_bytes(b"old\r\n")
    monkeypatch.setattr(recovery.focused, "generate", lambda *a, **kw: "bad")
    with pytest.raises(ValueError, match="Exhausted"):
        recovery.recover(
            tmp_path, [dict(name="x", path="a.rs", append=True, goal="test")], ["false"]
        )
    assert target.read_bytes() == b"old\r\n"


def test_reject_link(tmp_path, local):
    (tmp_path / "a.rs").symlink_to(tmp_path / "secret")
    with pytest.raises(ValueError, match="Unsafe"):
        recovery.recover(tmp_path, [dict(name="x", path="a.rs", goal="test")], ["true"])


def test_exact_replacement_and_verified_resume(tmp_path, monkeypatch, local):
    target = tmp_path / "src.rs"
    target.write_text("start old end")
    step = dict(name="x", path="src.rs", replace="old", goal="change")
    checks = []

    def verify(root, cmd, name):
        checks.append(name)
        if target.read_text() != "start new end":
            raise ValueError("not fixed")

    answers = iter(["new"])
    monkeypatch.setattr(recovery.focused, "generate", lambda *a, **kw: next(answers))
    monkeypatch.setattr(recovery, "check_step", verify)
    for _ in range(2):
        recovery.recover(tmp_path, [step], ["verify"], resume=True)
    assert checks == ["x", "x", "--all", "x", "--all"]


def test_compiler_line_is_unique_and_retested(monkeypatch):
    monkeypatch.setattr(recovery.focused, "generate", lambda *a, **kw: "let x = 2;")
    msg = "error[E0308]\n12 |     let x = nope;"
    draft = "let x = nope;"
    assert recovery.repair_line(None, draft, msg, "fix") == "let x = 2;"
    assert recovery.repair_line(None, draft * 2, msg, "fix") is None


def test_rust_interface_context():
    source = (
        "pub fn read(\n key:&str\n) -> Result<String, Error> {secret()}\nfn other() {}"
    )
    assert (
        recovery.signatures(source, "use read")
        == "pub fn read( key:&str ) -> Result<String, Error>"
    )


def test_rustc_standard_imports_only(tmp_path):
    draft = "pub fn send() { Command::new(name); }"
    error = "error[E0433]\n  1 + use std::process::Command;\n  1 + use std::process::Command;\n  1 + use evil::other;\n  1 + use std::process::Stdio;"
    repaired = recovery.peer_import(tmp_path / "a.rs", draft, error)
    assert repaired.count("use std::process::Command;") == 1
    assert "use std::process::Stdio;" in repaired and "evil" not in repaired


def test_migration_context_excludes_values(tmp_path):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001.sql").write_text(
        """
    CREATE TABLE log (
       id TEXT PRIMARY KEY,
       app_id TEXT REFERENCES apps(id),
       item TEXT NOT NULL REFERENCES items(key)
    );
    INSERT INTO log VALUES ('secret', 'owner', 'private');
    """
    )
    hints = recovery.evidence(tmp_path, "FOREIGN KEY constraint failed")
    assert "log.app_id references apps.id" in hints
    assert "log.item NOT NULL references items.key" in hints
    assert "private" not in hints and "secret" not in hints
