from pathlib import Path

from bb_code.project_memory import project_context
from bb_code.run_panel import get_run_panel


def test_followup_survives_restart_and_does_not_cross_projects(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    path = root / ".bb/runs.json"
    store = get_run_panel(path)
    first = store.start_run("Set up the app", "opencode", {"repository": str(root), "task": "Set up the app"})
    store.update_run(first["id"], status="completed", summary="Created demo-admin as workspace owner.")
    other = store.start_run("Other project", "opencode", {"repository": str(tmp_path / "other")})
    store.update_run(other["id"], status="completed", summary="Other project secret context")
    from bb_code.run_panel import _RunStore
    reloaded = _RunStore(path)
    text, sources = project_context(root, reloaded.list_runs())
    assert "demo-admin" in text
    assert "Other project secret context" not in text
    assert "run:" + first["id"] in sources
    assert "NOT the running application's filesystem" in text
    assert "nor proof its changes were applied" in text


def test_handoff_is_bounded_and_never_reads_credential_files(tmp_path):
    (tmp_path / ".bb").mkdir()
    (tmp_path / ".bb/project-context.md").write_text("Owner is demo-admin.\n" + "x" * 100000)
    (tmp_path / ".env").write_text("PASSWORD=do-not-read")
    text, sources = project_context(tmp_path, [])
    assert "Owner is demo-admin" in text
    assert len(text) < 8000
    assert "do-not-read" not in text
    assert sources == [".bb/project-context.md"]


def test_symlink_handoff_outside_project_is_not_loaded(tmp_path):
    root = tmp_path / "project"
    (root / ".bb").mkdir(parents=True)
    outside = tmp_path / "private.md"
    outside.write_text("outside project fact")
    (root / ".bb/project-context.md").symlink_to(outside)
    text, sources = project_context(root, [])
    assert "outside project fact" not in text
    assert not sources


def test_reading_run_history_creates_no_files(tmp_path):
    from bb_code.run_panel import get_run_panel

    panel = get_run_panel(tmp_path / ".bb/runs.json")
    assert panel.list_runs() == []
    assert panel.get_run("missing") is None
    assert list(tmp_path.iterdir()) == []

    run = panel.start_run("task", "local")
    assert [item["id"] for item in panel.list_runs()] == [run["id"]]


def test_large_brief_survives_clarification_rounds(tmp_path):
    brief = 'Build a project. ' + 'x' * 7800 + ' Stop after phase one.'
    runs = [dict(id=str(i), started_at=str(i), status='completed',
                 details={'repository':str(tmp_path), 'task':brief if not i else f'choice {i}'},
                 summary='Question? ' * 300) for i in range(9)]
    text, sources = project_context(tmp_path, runs)
    assert brief in text and 'choice 8' in text
    assert text.index(brief) < text.index('choice 8')
    assert 'run:0' in sources and 'run:8' in sources
    assert len(text) < 22000
