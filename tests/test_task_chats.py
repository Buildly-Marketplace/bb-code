from pathlib import Path

import pytest

from bb_code import focused, sections, task_chats


def test_isolated_threads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    data = {"root": str(tmp_path), "action": "create", "title": "One", "text": "private handoff"}
    task = task_chats.tasks(tmp_path, data)[0]
    assert (tmp_path / "tasks.sqlite3").stat().st_mode & 0o077 == 0
    assert "private handoff" in task_chats.context(tmp_path, task["id"])
    with pytest.raises(ValueError):
        task_chats.find(tmp_path / "other", task["id"])
    with pytest.raises(ValueError):
        task_chats.request(tmp_path, {**data, "action": "review", "id": task["id"]})
    with pytest.raises(ValueError):
        task_chats.request(tmp_path, {**data, "action": "record", "role": "AI"})
    monkeypatch.setattr(
        task_chats.delegation,
        "fallback",
        lambda *a, **kw: lambda prompt: ("check tests", "openai/mock"),
    )
    item = task_chats.request(
        tmp_path,
        {
            **data,
            "action": "review",
            "approve": True,
            "provider": "openai",
            "id": task["id"],
            "text": "scope",
        },
    )[0]
    assert item["entries"][-1] == ["openai/mock", "scope\n\ncheck tests"]
    assert item["stage"] == "Planned"


def test_section_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    brief = "a.md: # First :: explain | safe; ## Next :: explain | offline"
    values = iter(["# First\nsafe", "## Next\nwrong", "## Next\noffline"])
    monkeypatch.setattr(focused, "generate", lambda *a, **kw: next(values))
    sections.compose(None, tmp_path, "a.md", brief, lambda: None)
    result = (tmp_path / "a.md").read_text()
    assert result == "# First\nsafe\n\n## Next\noffline\n"
    with pytest.raises(ValueError):
        sections.validate(brief, "a.md", result.replace("safe", "missing"))


def test_auto_split() -> None:
    brief = "a.md: Explain `local` storage. Describe rollback. List checks."
    assert len(sections.contracts(brief, "a.md")) == 3
    with pytest.raises(ValueError):
        sections.validate(brief, "a.md", "# only one")
    brief = "a.py: def one(): :: first | return 1; def two(): :: second | return 2"
    sections.validate(brief, "a.py", "def one(): return 1\ndef two(): return 2")
    with pytest.raises(ValueError):
        sections.validate(brief, "a.py", "def one(): return 2\ndef two(): return 2")


def test_plan_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from bb_code import model_router

    attempts = []
    monkeypatch.setattr(model_router.OllamaClient, "ensure_model_available", lambda self: None)
    monkeypatch.setattr(model_router.usage, "record", lambda *args: None)

    def post(url: str, json: dict, timeout: int) -> SimpleNamespace:
        attempts.append(json)
        if len(attempts) == 1:
            return SimpleNamespace(status_code=400, text="model does not support thinking")
        return SimpleNamespace(status_code=200, json=lambda: {"response": "ready"})

    monkeypatch.setattr(model_router.requests, "post", post)
    client = model_router.OllamaClient(think=True, num_ctx=4096)
    assert client._generate("test", False) == "ready"
    assert attempts[0]["think"] is True
    assert attempts[1] == {**attempts[0], "think": False}


def test_prompt_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    task_chats.history(tmp_path, "", "one", "answer")
    task_chats.history(tmp_path, "", "two\nlines", "second")
    assert task_chats.history(tmp_path, "named") == []
    assert task_chats.history(tmp_path / "other", "") == []
    assert task_chats.history(tmp_path, "") == [("one", "answer"), ("two\nlines", "second")]
