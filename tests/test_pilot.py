import sys
from types import SimpleNamespace

import pytest

from bb_code import pilot


def test_static_discovery(tmp_path):
    (tmp_path / "api.py").write_text(
        """raise RuntimeError()
class Api:
    async def read(self, key, /, limit=99, *, token='secret') -> bytes: ...
def _private(): ...
"""
    )
    (tmp_path / "oops.py").write_text("broken(")
    (tmp_path / "link.py").symlink_to(tmp_path / "api.py")
    assert (
        pilot.discover(tmp_path, "read")
        == "api.py: Api.read(self, key, /, limit=..., *, token=...) -> bytes"
    )


TEST = """from calc import increment
def test_increment():
    assert increment(2) == 3
def test_negative():
    assert increment(-1) == 0
"""
PLAN = [{"path": "calc.py", "goal": "increment a number"}]


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(
        pilot, "resolve_settings", lambda root: SimpleNamespace(provider="ollama")
    )


def test_real_verifier_and_recovery(tmp_path, local, monkeypatch):
    responses = iter(
        ["bad(", TEST, "def increment(x): return x", "def increment(x): return x+1"]
    )
    prompts = []

    def generate(settings, prompt, **kwargs):
        prompts.append(prompt)
        return next(responses)

    monkeypatch.setattr(pilot, "generate", generate)
    pilot.pilot(tmp_path, PLAN, sys.executable)
    assert "FAILED test_calc" in prompts[-1]
    assert (tmp_path / "test_calc.py").read_text() == TEST
    pilot.pilot(tmp_path, PLAN, sys.executable, resume=True)
    with pytest.raises(ValueError, match="clean checkout"):
        pilot.pilot(tmp_path, PLAN, sys.executable)


@pytest.mark.parametrize(
    "bad",
    [
        TEST.replace("calc", "other"),
        TEST.replace("test_negative", "test_increment"),
        TEST.replace("assert increment(2) == 3", "pass"),
        TEST + "pytest.skip()",
    ],
)
def test_bad_harness(bad):
    with pytest.raises(ValueError):
        pilot.harness(bad, "calc")


def test_unsafe_output(tmp_path, local):
    (tmp_path / "calc.py").symlink_to(tmp_path / "existing.py")
    with pytest.raises(ValueError, match="Unsafe"):
        pilot.pilot(tmp_path, PLAN, sys.executable, True)


@pytest.mark.parametrize(
    "source",
    [
        "import calc\ndef test_one(): assert True\ndef test_two(): assert True",
        TEST.replace("assert increment(2) == 3", "missing_fixture()"),
    ],
)
def test_probe_rejects_broken_or_vacuous_tests(tmp_path, source):
    test = tmp_path / "test_calc.py"
    path = tmp_path / "calc.py"
    test.write_text(source)
    with pytest.raises(ValueError):
        pilot.probe(path, test, sys.executable)
    assert not path.exists()


def test_target_calls():
    pilot.harness(TEST, "calc", ["increment"])
    pilot.harness(
        TEST.replace("from calc import increment", "import calc as c")
        .replace("increment(", "c.increment(")
        .replace("test_c.increment", "test_increment"),
        "calc",
        ["increment"],
    )
    with pytest.raises(ValueError, match="decrement"):
        pilot.harness(TEST, "calc", ["decrement"])


def test_fixture_may_call_target(tmp_path):
    test = tmp_path / "test_calc.py"
    test.write_text(
        """import pytest
import calc
@pytest.fixture
def db():
    return calc.setup()
def test_connected(db):
    assert db
def test_read(db):
    assert db.read()
"""
    )
    pilot.probe(tmp_path / "calc.py", test, sys.executable)


def test_fixture_shape(tmp_path):
    (tmp_path / "examples").mkdir()
    (tmp_path / "examples/map.json").write_text(
        '{"app":{"name":"secret"},"version":"1.0.0"}'
    )
    shape = pilot.discover(tmp_path.resolve(), "Read examples/map.json")
    assert '"app": {"name": "str"}, "version": "str"' in shape
    assert "secret" not in shape


def test_import_completion():
    draft = "from __future__ import annotations\nimport json\nwith pytest.raises(ValueError): json.loads('')"
    fixed = pilot.complete_imports(draft)
    compile(fixed, "draft", "exec")
    assert "import pytest" in fixed
    assert fixed == pilot.complete_imports(fixed)


def test_sql_shape_without_defaults(tmp_path):
    (tmp_path / "store.py").write_text(
        """db.execute("CREATE TABLE IF NOT EXISTS maps (id INTEGER PRIMARY KEY, body TEXT DEFAULT 'secret')")"""
    )
    assert pilot.discover(tmp_path, "maps") == "store.py: table maps(id, body)"


def test_separate_check_brief(tmp_path, local, monkeypatch):
    prompts = []

    def generate(settings, prompt, **kwargs):
        prompts.append(prompt)
        return TEST if len(prompts) == 1 else "def increment(x): return x+1"

    monkeypatch.setattr(pilot, "generate", generate)
    pilot.pilot(
        tmp_path,
        [dict(PLAN[0], checks="Check signed inputs", calls=["increment"])],
        sys.executable,
    )
    assert "Check signed inputs" in prompts[0]
    assert PLAN[0]["goal"] not in prompts[0]
    assert PLAN[0]["goal"] in prompts[1]
