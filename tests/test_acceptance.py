import json
import pytest
from types import SimpleNamespace
from bb_code import acceptance


def fixture():
    return dict(
        cases=[dict(input="hi", expected="yes"), dict(input="bye", expected="no")],
        recovery=["inspect error", "narrow change"],
    )


def test_cases_require_distinct_inputs(monkeypatch):
    obj = fixture()
    obj["cases"][1]["input"] = "hi"
    monkeypatch.setattr(
        acceptance.focused, "generate", lambda *a, **kw: json.dumps(obj)
    )
    with pytest.raises(ValueError, match="distinct"):
        acceptance.propose(None, "goal", "contract")


def test_checker_rejects_before_any_edit(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    reports = tmp_path / "reports"
    step = dict(name="example", goal="goal", path="file.rs", contract="strings")
    events = []
    monkeypatch.setattr(
        acceptance, "resolve_settings", lambda _: SimpleNamespace(provider="ollama")
    )

    def generate(*args, **kwargs):
        events.append("plan")
        return json.dumps(fixture())

    def check(root, command, name):
        assert name == "--red-example" and not (root / "file.rs").exists()
        events.append("validate")
        if len(events) == 2:
            raise ValueError("bad case")

    def recover(root, work, *args, **kwargs):
        events.append("edit")
        assert work[0]["recovery"] == fixture()["recovery"]

    monkeypatch.setattr(acceptance.focused, "generate", generate)
    monkeypatch.setattr(acceptance, "check_step", check)
    monkeypatch.setattr(acceptance, "recover", recover)
    acceptance.run(root, [step], ["verify"], reports)
    assert events == ["plan", "validate", "plan", "validate", "edit"]
    acceptance.run(root, [step], ["verify"], reports, resume=True)
    assert events[-2:] == ["validate", "edit"]
    with pytest.raises(ValueError, match="matching"):
        acceptance.run(
            root, [dict(step, contract="changed")], ["verify"], reports, resume=True
        )


def test_recovery_applies_exact_mutability_suggestion():
    from bb_code.recovery import repair_line

    msg = "error[E0596]: cannot borrow\n12 |     let mut stream = reader();"
    assert (
        repair_line(None, "let stream = reader();", msg, "")
        == "let mut stream = reader();"
    )


def test_finite_domains_and_repeated_cases(monkeypatch):
    obj = fixture()
    obj["cases"].append(dict(obj["cases"][0]))
    monkeypatch.setattr(
        acceptance.focused, "generate", lambda *a, **kw: json.dumps(obj)
    )
    assert len(acceptance.propose(None, "x", "y", inputs=["hi", "bye"])["cases"]) == 2
    with pytest.raises(ValueError, match="expectation"):
        acceptance.propose(None, "x", "y", outputs=["ok", "error"])


def test_replan_after_second_failure(tmp_path, monkeypatch):
    from bb_code import recovery

    monkeypatch.setattr(
        recovery, "resolve_settings", lambda _: SimpleNamespace(provider="ollama")
    )
    prompts = []
    answers = iter(["bad1", "bad2", "resolve ambiguous type", "good"])

    def generate(settings, prompt, **kwargs):
        prompts.append(prompt)
        return next(answers)

    def check(root, command, name):
        if (root / "file.txt").read_text().strip() != "good":
            raise ValueError("type error")

    monkeypatch.setattr(recovery.focused, "generate", generate)
    monkeypatch.setattr(recovery, "check_step", check)
    recovery.recover(
        tmp_path,
        [
            dict(
                name="try",
                path="file.txt",
                goal="fix",
                recovery=["check API", "verify type"],
            )
        ],
        ["check"],
    )
    assert "check API" in prompts[1]
    assert "type error" in prompts[2]
    assert "resolve ambiguous type" in prompts[3]
