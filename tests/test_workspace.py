from pathlib import Path
from types import SimpleNamespace

import pytest

from bb_code.workspace import directory_entries, editor_file, save_editor_file, FileConflict, file_index, agent_file, agent_activity
from bb_code.opencode_runner import git, snapshot


def test_lazy_explorer_reaches_deep_folders_and_paginates(tmp_path):
    target = tmp_path / 'a/b/c/d/e/f/g'
    target.mkdir(parents=True)
    (target / 'deep.swift').write_text('let answer = 42\n')
    assert directory_entries(tmp_path, 'a/b/c/d/e/f/g')['entries'][0]['name'] == 'deep.swift'
    for i in range(505): (tmp_path / f'file{i:03}.txt').write_text('')
    first = directory_entries(tmp_path)
    second = directory_entries(tmp_path, offset=first['next_offset'])
    assert len(first['entries']) == 500
    assert len(second['entries']) == 6
    assert file_index(tmp_path, 'deep.swift')['files'] == ['a/b/c/d/e/f/g/deep.swift']


def test_editor_detects_conflicts_without_overwriting_disk(tmp_path):
    path = tmp_path / 'main.swift'
    path.write_text('before\n')
    opened = editor_file(tmp_path, 'main.swift')
    path.write_text('external change\n')
    with pytest.raises(FileConflict):
        save_editor_file(tmp_path, 'main.swift', 'draft\n', opened['revision'])
    assert path.read_text() == 'external change\n'
    current = editor_file(tmp_path, 'main.swift')
    saved = save_editor_file(tmp_path, 'main.swift', 'saved\n', current['revision'])
    assert saved['content'] == 'saved\n'


def test_binary_and_large_files_are_not_editable(tmp_path):
    (tmp_path / 'data.bin').write_bytes(b'\0\xff')
    (tmp_path / 'large.txt').write_bytes(b'a' * 2_000_001)
    for path in ['data.bin', 'large.txt']:
        assert editor_file(tmp_path, path)['read_only']
        with pytest.raises(ValueError): save_editor_file(tmp_path, path, 'bad', 'revision')


def test_explorer_and_editor_reject_escape(tmp_path):
    root = tmp_path / 'root'; root.mkdir()
    (tmp_path / 'outside.txt').write_text('outside')
    (root / 'link.txt').symlink_to(tmp_path / 'outside.txt')
    assert directory_entries(root)['entries'] == []
    with pytest.raises(ValueError): editor_file(root, '../outside.txt')
    with pytest.raises(ValueError): editor_file(root, 'link.txt')
    with pytest.raises(ValueError): directory_entries(root, '..')


def test_agent_diff_uses_initial_snapshot_and_is_read_only(tmp_path):
    root = tmp_path / 'repo';root.mkdir()
    git(root, 'init', '-q');git(root, 'config', 'user.name', 'Test');git(root, 'config', 'user.email', 'test@localhost')
    (root / 'code.py').write_text('before\n');git(root, 'add', '.');git(root, 'commit', '-qm', 'fixture')
    directory = root / '.bb/agent-runs'; worktree = directory / 'test/worktree'
    baseline = snapshot(root, worktree)
    (worktree / 'code.py').write_text('after\n')
    run = {'id':'test','provider':'opencode','details':{'baseline':baseline,'tools':[{'id':'tool1','tool':'edit','state':{'status':'completed','input':{'filePath':str(worktree/'code.py')}}}]}}
    runner = SimpleNamespace(directory=directory, store=SimpleNamespace(get_run=lambda run_id:run))
    diff = agent_file(runner, 'test', 'code.py')
    assert (diff['before'],diff['after'],diff['read_only']) == ('before\n','after\n',True)
    activity = agent_activity(runner, 'test')
    assert activity['tools'][0]['path'] == 'code.py'
    assert activity['changes'][0]['path'] == 'code.py'
    with pytest.raises(ValueError): agent_file(runner, 'test', '../protocol.jsonl')
    assert (root/'code.py').read_text() == 'before\n'
