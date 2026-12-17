import json
import sys
from pathlib import Path

import pytest

from bb_code import delivery, focused, task_graph


@pytest.mark.parametrize("needs", [["b"], ["a"], ["other"], "a"])
def test_invalid_edges(needs: object) -> None:
    with pytest.raises(ValueError):
        task_graph.ordered({"a": "", "b": ""}, {"a": ["b"], "b": needs})


def test_doc_prerequisite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(focused, "generate", lambda *a, **kw: "[]")
    edges = {}
    goals = delivery.plan(None, "API.md: Describe src/api.rs.", ["API.md", "src/api.rs"], edges)
    assert list(goals) == ["src/api.rs", "API.md"]
    assert edges["API.md"] == ["src/api.rs"]


@pytest.mark.parametrize("fail", [True, False])
def test_repair_transaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail: bool) -> None:
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    graph = {"c.py": ["b.py"], "b.py": ["a.py"], "a.py": [], "other.py": []}
    plan = [
        {"path": k, "goal": "implement", "needs": v, "checks": ["test"]} for k, v in graph.items()
    ]
    for path in graph:
        (tmp_path / path).write_text("def old(): pass\n")
        (tmp_path / path).chmod(0o755)
    prompts = []

    def generate(settings: object, prompt: str, *args: object, **kwargs: object) -> str:
        prompts.append(prompt)
        return json.dumps(plan) if len(prompts) == 1 else "def changed(value): pass"

    monkeypatch.setattr(focused, "generate", generate)
    check = [
        sys.executable,
        "-c",
        f"""
import sys
from pathlib import Path
name=sys.argv[1]
with open("trace","a") as f: print(name,file=f)
def old(path): return 'old' in Path(path).read_text()
if name=='--all':
    for item in ['a.py','c.py']:
        if old(item):
            sys.exit('BCODE_REPAIR: '+item)
    if {fail}: sys.exit('still broken')
if name=='b.py' and not old('a.py') and old(name): sys.exit('wrong interface')
""",
    ]
    if fail:
        with pytest.raises(ValueError, match="still broken"):
            delivery.deliver(tmp_path, "demo", list(graph), check, resume=True)
    else:
        delivery.deliver(tmp_path, "demo", list(graph), check, resume=True)
    trace = (tmp_path / "trace").read_text().splitlines()
    assert trace.count("other.py") == 1
    assert trace.count("c.py") == 3
    assert "changed(value)" in prompts[2]
    for path in graph:
        target = tmp_path / path
        assert target.stat().st_mode & 0o777 == 0o755
        if fail or path == "other.py":
            assert target.read_text() == "def old(): pass\n"
        else:
            assert "changed" in target.read_text()


def test_replan_after_cycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    replies = iter(
        [
            '[{"path":"a.py","goal":"first","needs":["a.py"]}]',
            '[{"path":"a.py","goal":"first","needs":[],"checks":["works"]}]',
            "value = 1",
        ]
    )
    monkeypatch.setattr(focused, "generate", lambda *args, **kwargs: next(replies))
    delivery.deliver(tmp_path, "demo", ["a.py"], [sys.executable, "-c", "pass"])
    assert (tmp_path / "a.py").read_text().strip() == "value = 1"


def test_markdown_uses_document_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def generate(settings: object, prompt: str, *args: object) -> str:
        assert "complete Markdown document" in prompt
        assert "ONLY source code" not in prompt
        assert "fn example()" in prompt
        return "# Guide"

    monkeypatch.setattr(focused, "generate", generate)
    focused.artifact(None, tmp_path, "GUIDE.md", "Explain", lambda: None, context="fn example()")
    assert (tmp_path / "GUIDE.md").read_text().strip() == "# Guide"
