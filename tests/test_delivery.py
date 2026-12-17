import json
import sys
import pytest
from bb_code import delivery, focused, gpu
from bb_code.dependency_context import evidence


def test_gpu_slot(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    with gpu.lease("http://alderaan.home:11434", "a"):
        with pytest.raises(TimeoutError):
            with gpu.lease("http://ALDERAAN.home:11434/", "b", timeout=0):
                pytest.fail()
        with gpu.lease("http://localhost:11434", "b", timeout=0):
            pass
    with gpu.lease("http://alderaan.home:11434", "b", timeout=0):
        pass


def test_wait_cancel_and_release(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(gpu, "foreign_model", lambda *_: True)
    messages = []

    def cancel():
        if messages:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        with gpu.lease(
            "http://host", "a", notify=messages.append, cancel=cancel, grace=2
        ):
            pytest.fail()
    with gpu.lease("http://host", "a", timeout=0):
        pass


def test_locked_symbols(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    lib = tmp_path / ".cargo/registry/src/index/example-1.2.3/src/lib.rs"
    lib.parent.mkdir(parents=True)
    lib.write_text("pub fn fill(bytes: &mut [u8]) {}\nfn hidden() {}")
    (tmp_path / "Cargo.lock").write_text('[[package]]\nname="example"\nversion="1.2.3"')
    (tmp_path / "requirements.txt").write_text(
        "ok==1.2\nhttps://user:password@host/v1.2"
    )
    out = evidence(tmp_path, "unresolved import example")
    assert "fill" in out and "1.2.3" in out and "ok==" in out
    assert "password" not in out and "hidden" not in out


def test_plan_delivery_runs_independent_checks(tmp_path, monkeypatch):
    replies = iter(
        [
            json.dumps(
                [dict(path="a.py", goal="start"), dict(path="a.py", goal="repeat")]
            ),
            "x=1",
            "y=2",
        ]
    )
    monkeypatch.setattr(focused, "generate", lambda *a, **kw: next(replies))
    delivery.deliver(
        tmp_path,
        "two outputs",
        ["a.py", "b.py"],
        [sys.executable, "-c", "import sys;open('log','a').write(sys.argv[1]+' ')"],
    )
    assert (tmp_path / "log").read_text() == "a.py b.py --all "
    with pytest.raises(ValueError):
        delivery.plan(None, "test", ["../outside.py"])


def test_failed_check_rolls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(focused, "generate", lambda *a, **kw: "bad")
    with pytest.raises(ValueError):
        focused.artifact(
            None,
            tmp_path,
            "foo.json",
            "task",
            lambda: (_ for _ in ()).throw(ValueError("wrong")),
        )
    assert not (tmp_path / "foo.json").exists()


def test_desktop_milestones():
    assert delivery.milestones("Build a feature\n- create model\n- add CLI") == [
        "create model",
        "add CLI",
    ]
    assert delivery.milestones("write tests and then implement") == [
        "write tests",
        "implement",
    ]
    assert delivery.milestones("what changed?") == []


def test_named_contract_and_repair_rollback(tmp_path, monkeypatch):
    brief = 'alpha.py: do A\nbeta.py: do B\n{"rights":{"field":["read"]}}'
    context = delivery.contract(brief, "src/alpha.py")
    assert "do A" in context and "do B" not in context and "list" in context
    target = tmp_path / "alpha.py"
    target.write_text("original")

    def fail(*args, **kw):
        target.write_text("replacement")
        raise ValueError("failed validation")

    monkeypatch.setattr(focused, "artifact", fail)
    with pytest.raises(ValueError):
        delivery.repair(None, tmp_path, "alpha.py", brief, "bad", lambda: None)
    assert target.read_text() == "original"


def test_shared_queue_blocks_other_processes(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setenv("BB_CODE_GPU_QUEUE_DIR", str(tmp_path))
    code = """from bb_code.gpu import lease
try:
    with lease('http://gpu:11434', 'other', timeout=0):
        print('entered')
except TimeoutError:
    print('queued')
"""
    with gpu.lease("http://gpu:11434", "first"):
        assert "queued" in subprocess.check_output(
            [sys.executable, "-c", code], text=True
        )
    assert "entered" in subprocess.check_output([sys.executable, "-c", code], text=True)


def test_resume_reuses_only_matching_plan(tmp_path, monkeypatch):
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path / "state"))
    n = []

    def gen(*args, **kwargs):
        n.append(1)
        return '[{"path":"one.py","goal":"start"}]'

    monkeypatch.setattr(focused, "generate", gen)
    (tmp_path / "one.py").write_text("x=1")
    for brief in ("same", "same", "different"):
        delivery.deliver(
            tmp_path, brief, ["one.py"], [sys.executable, "-c", "pass"], resume=True
        )
    assert len(n) == 2


def test_targeted_function_repair(monkeypatch):
    text = "def other(): return 2\ndef rule(x): return False\n"
    monkeypatch.setattr(
        focused, "generate", lambda *a, **kw: "def rule(x): return bool(x)"
    )
    out = focused.function_repair(None, text, "validate", "assert rule(True)")
    assert "def other(): return 2" in out and "return bool(x)" in out
    monkeypatch.setattr(focused, "generate", lambda *a, **kw: "def rule(): return True")
    with pytest.raises(ValueError):
        focused.function_repair(None, text, "validate", "assert rule(True)")


def test_step_brief_keeps_globals_and_matching_globs():
    brief = "All local\nx.py: logic\nsamples/*.json: fixtures"
    assert delivery.step_brief(brief, "src/x.py") == "All local\nx.py: logic"
    assert (
        delivery.step_brief(brief, "samples/a.json")
        == "All local\nsamples/*.json: fixtures"
    )


@pytest.mark.parametrize("target", ["a.py", "unapproved.py"])
def test_integration_repair_stays_within_plan(tmp_path, monkeypatch, target):
    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    replies = iter(["[]", "x=1", "x=2"])
    monkeypatch.setattr(focused, "generate", lambda *args, **kwargs: next(replies))
    check = [
        sys.executable,
        "-c",
        f"""
import sys
if sys.argv[1] == '--all' and 'x=2' not in open('a.py').read():
    print('BCODE_REPAIR: {target}', file=sys.stderr)
    print('x'*4000, file=sys.stderr)
    sys.exit(1)
""",
    ]
    if target == "a.py":
        delivery.deliver(tmp_path, "demo", ["a.py"], check)
        assert (tmp_path / "a.py").read_text().strip() == "x=2"
    else:
        with pytest.raises(ValueError, match="BCODE_REPAIR"):
            delivery.deliver(tmp_path, "demo", ["a.py"], check)
        assert not (tmp_path / target).exists()
        assert (tmp_path / "a.py").read_text().strip() == "x=1"


def test_markdown_examples_survive_response_cleanup():
    doc = "# Usage\n```sh\nbcode .\n```\nMore examples"
    assert focused.unwrap_response(f"```markdown\n{doc}\n```") == doc
    assert focused.unwrap_response(doc) == doc
