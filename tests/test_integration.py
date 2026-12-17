from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from bb_code import recovery
from bb_code.integration import diagnose, validate_flow

FLOW = "#[test]\nfn flow(){owner::grant(); assert!(dashboard::read());}"
CALLS = ["owner::grant", "dashboard::read"]


@pytest.mark.parametrize(
    "source",
    [
        FLOW.replace("owner::grant()", "other()"),
        FLOW.replace("owner::grant()", 'println!("owner::grant()")'),
        FLOW.replace("assert!", "dbg!"),
        "#[ignore]" + FLOW,
        FLOW.replace("owner::grant();", "owner::grant();assert!(true); } #[test] fn other(){"),
    ],
)
def test_require_real_calls(source: str) -> None:
    with pytest.raises(ValueError):
        validate_flow(source, CALLS)


def test_multiple_modules_required() -> None:
    with pytest.raises(ValueError):
        validate_flow(FLOW, CALLS[:1])


def test_repeat_diagnosis() -> None:
    history: Counter[str] = Counter()
    assert not diagnose(
        history, "src/app.tsx 40ms\napp.tsx(1,1): error TS2304: Cannot find name 'x'"
    )
    assert "exporting module" in diagnose(
        history, "app.tsx(9,5): error TS2304: Cannot find name 'x'"
    )
    assert not diagnose(history, "error[E0308]: mismatched types")
    assert "ownership" in diagnose(history, "error[E0308]: mismatched types")


def test_flow_is_held_fixed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recovery, "resolve_settings", lambda _: SimpleNamespace(provider="ollama"))
    prompts = []

    def generate(settings: object, prompt: str, **kwargs: object) -> str:
        prompts.append(prompt)
        return FLOW if len(prompts) == 1 else "fn product(){}"

    monkeypatch.setattr(recovery.focused, "generate", generate)

    def check(root: Path, command: list[str], name: str) -> None:
        if name == "code":
            (root / "flow.rs").write_text("changed")

    monkeypatch.setattr(recovery, "check_step", check)
    plan = [
        {"name": "flow", "path": "flow.rs", "goal": "exercise isolation", "integration": CALLS},
        {"name": "code", "path": "product.rs", "goal": "implementation detail"},
    ]
    with pytest.raises(ValueError, match="Frozen integration"):
        recovery.recover(tmp_path, plan, ["check"], attempts=1)
    assert "implementation detail" not in prompts[0]
    assert (tmp_path / "flow.rs").read_text() == FLOW
    assert not (tmp_path / "product.rs").exists()


def test_cargo_summary_is_not_the_failure() -> None:
    counts: Counter[str] = Counter()
    msg = "error: test failed, to rerun pass --bin test\nthread 'test' panicked at file.rs:10:3:\n"
    assert not diagnose(counts, msg + "wrong grant")
    assert not diagnose(counts, msg + "wrong alias")
    assert "wrong grant" in diagnose(counts, msg.replace("10:3", "12:8") + "wrong grant")


def test_rust_match_diagnosis() -> None:
    counts: Counter[str] = Counter()
    err = "error[E0308]: `match` arms have incompatible types"
    assert not diagnose(counts, err)
    assert "semicolon" in diagnose(counts, err)


def test_import_hint_preserves_rust_match_arm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        recovery.focused, "generate", lambda *a, **kw: "use rusqlite::types::ValueRef;"
    )
    draft = "match value {\nValueRef::Null => None,\n}"
    error = "error[E0433]: cannot find type `ValueRef` in this scope\n82 | ValueRef::Null => None,"
    fixed = recovery.repair_line(None, draft, error, "fix")
    assert fixed == draft.replace("ValueRef::", "rusqlite::types::ValueRef::")
