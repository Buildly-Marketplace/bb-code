import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from bb_code import delegation, repository, usage
from bb_code.repo_cli import repo_app


def test_origin(monkeypatch):
    monkeypatch.setattr(
        repository, "git", lambda *_: "git@github.com:toladata/TolaGrants.git"
    )
    assert repository.target(Path.cwd()) == "toladata/TolaGrants"
    monkeypatch.setattr(repository, "git", lambda *_: "https://someone@github.com/a/b")
    with pytest.raises(ValueError):
        repository.target(Path.cwd())


def test_condition():
    text = "if (\n    x\n    or y\n):\n    pass\n"
    assert repository.replace_line(text, "if x or y:", "if x:") == "if x:\n    pass\n"
    with pytest.raises(ValueError):
        repository.replace_line(text * 2, "if x or y:", "if x:")


def test_trust():
    result = CliRunner().invoke(repo_app, ["solve", "1", "adapter.py"])
    assert result.exit_code != 0
    assert "trusted" in result.output


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_delegation(provider, tmp_path, monkeypatch):
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(delegation, "target", lambda root: "owner/project")
    monkeypatch.setattr(
        delegation.providers, "profiles", lambda: {provider: {"model": "example"}}
    )
    monkeypatch.setattr(delegation.providers, "credential", lambda name: "example")
    calls = []

    def post(url, **kw):
        calls.append(url)
        assert kw["allow_redirects"] is False
        block = {
            "type": "text" if provider == "anthropic" else "output_text",
            "text": "[]",
        }
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "content": [block],
                "output": [{"content": [block]}],
                "usage": {"input_tokens": 4, "output_tokens": 2},
            },
        )

    monkeypatch.setattr(delegation.requests, "post", post)
    recorded = []
    monkeypatch.setattr(usage, "record", lambda *args, **kw: recorded.append(args))
    args = tmp_path, ".", "app.py", provider
    request = delegation.fallback(*args)
    with pytest.raises(ValueError):
        request("test")
    path, key = delegation.policy(*args)
    path.write_text(json.dumps(key))
    with pytest.raises(ValueError):
        request("API_KEY = test")
    with pytest.raises(ValueError):
        delegation.fallback(tmp_path, ".", "other.py", provider)("test")
    assert not calls
    assert request("test")[0] == "[]"
    assert recorded[0][0] == provider
    assert len(calls) == 1
    path.unlink()
    with pytest.raises(ValueError):
        request("test")
    assert delegation.fallback(*args, once=True)("test")[0] == "[]"


def test_responses_usage():
    tokens = usage.normalize_usage(
        "openai",
        {
            "input_tokens": 10,
            "output_tokens": 4,
            "input_tokens_details": {"cached_tokens": 3},
            "output_tokens_details": {"reasoning_tokens": 2},
        },
    )
    assert tokens["cached_input_tokens"] == 3 and tokens["reasoning_tokens"] == 2


def test_changed_candidate(tmp_path, monkeypatch):
    (tmp_path / "issue.json").write_text('{"repo":"test/repo"}')
    monkeypatch.setattr(repository, "target", lambda *_: "test/repo")
    monkeypatch.setattr(repository, "git", lambda *_: "dirty")
    with pytest.raises(ValueError, match="changed"):
        repository.publish(tmp_path / "candidate", True)
