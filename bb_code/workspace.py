"""Bounded, lazy IDE file access and read-only views of agent worktrees."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess

SKIP = {'.git', '.bb', '.venv', 'venv', 'node_modules', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.build'}
MAX_FILE_BYTES = 2_000_000


class FileConflict(ValueError):
    pass


def safe_path(root: Path, path: str) -> Path:
    base = root.resolve()
    target = (base / path).resolve()
    if not target.is_relative_to(base):
        raise ValueError('Path escapes workspace')
    return target


def directory_entries(root: Path, path: str = '', offset: int = 0, limit: int = 500) -> dict:
    directory = safe_path(root, path)
    if not directory.is_dir():
        raise ValueError('Choose a directory')
    if any(p in SKIP for p in directory.relative_to(root.resolve()).parts):
        raise ValueError('This directory is excluded from the explorer')
    entries = []
    for child in directory.iterdir():
        if child.name in SKIP or child.is_symlink():
            continue
        entries.append({'name': child.name, 'path': child.relative_to(root.resolve()).as_posix(),
                        'type': 'dir' if child.is_dir() else 'file', 'collapsed': True, 'loaded': False})
    entries.sort(key=lambda item: (item['type'] != 'dir', item['name'].lower()))
    start = max(0, offset)
    end = start + min(max(limit, 1), 500)
    return {'entries': entries[start:end], 'next_offset': end if end < len(entries) else None, 'total': len(entries)}


def file_index(root: Path, query: str = '', limit: int = 100) -> dict:
    matches = []
    inspected = 0
    truncated = False
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (Path(directory) / d).is_symlink())
        for name in sorted(files):
            inspected += 1
            if inspected > 50000:
                truncated = True
                break
            target = Path(directory) / name
            if target.is_symlink():
                continue
            path = target.relative_to(root).as_posix()
            if query.casefold() in path.casefold():
                matches.append(path)
                if len(matches) >= limit:
                    truncated = True
                    break
        if truncated:
            break
    return {'files': matches, 'truncated': truncated}


def editor_file(root: Path, path: str) -> dict:
    target = safe_path(root, path)
    if not target.is_file():
        raise FileNotFoundError(path)
    if target.stat().st_size > MAX_FILE_BYTES:
        return {'path': path, 'content': '', 'read_only': True, 'reason': 'This file exceeds the 2 MB editor limit.'}
    content = target.read_bytes()
    revision = hashlib.sha256(content).hexdigest()
    try:
        text = content.decode('utf-8')
        if '\0' in text:
            raise UnicodeError()
    except UnicodeError:
        return {'path': path, 'content': '', 'revision': revision, 'read_only': True, 'reason': 'Binary file — open in an external application.'}
    return {'path': path, 'content': text, 'revision': revision, 'read_only': False}


def save_editor_file(root: Path, path: str, content: str, revision: str) -> dict:
    target = safe_path(root, path)
    if any(p in SKIP for p in target.relative_to(root.resolve()).parts):
        raise ValueError('Cannot edit an excluded path')
    before = editor_file(root, path)
    if before['read_only']:
        raise ValueError(before['reason'])
    if not revision or revision != before['revision']:
        raise FileConflict('This file changed on disk. Reload it or compare your draft before saving.')
    raw = content.encode('utf-8')
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError('File exceeds the 2 MB editor limit')
    # Save directly to preserve permissions and links; never overwrite a changed revision knowingly.
    target.write_bytes(raw)
    return editor_file(root, path)


def changed_files(root: Path) -> list[dict]:
    result = subprocess.run(['git', '-C', str(root), 'status', '--porcelain=v1', '-z', '--untracked-files=all'],
                            capture_output=True, timeout=5)
    if result.returncode:
        return []
    fields = result.stdout.decode(errors='replace').split('\0')
    records = []
    i = 0
    while i < len(fields):
        field = fields[i]
        i += 1
        if len(field) < 4:
            continue
        status, path = field[:2], field[3:]
        if 'R' in status or 'C' in status:
            i += 1
        if '.bb' in Path(path).parts:
            continue
        records.append({'path': path, 'status': status.strip(), 'kind': 'added' if status == '??' or 'A' in status else 'deleted' if 'D' in status else 'modified'})
    return records


def agent_activity(runner, run_id: str) -> dict:
    run = runner.store.get_run(run_id)
    if not run or run['provider'] != 'opencode':
        raise ValueError('Agent run not found')
    worktree = runner.directory / run_id / 'worktree'
    changes = changed_files(worktree) if worktree.is_dir() else []
    tools = []
    for index, part in enumerate(run['details'].get('tools', [])):
        state = part.get('state') or {}
        args = state.get('input') or {}
        path = args.get('filePath', args.get('path', ''))
        if path:
            try:
                path = safe_path(worktree, path).relative_to(worktree.resolve()).as_posix()
            except ValueError:
                path = ''
        tools.append({'id': part.get('id') or str(index), 'tool': part.get('tool'), 'status': state.get('status'),
                      'path': path, 'command': args.get('command', ''), 'title': state.get('title', ''),
                      'exit': (state.get('metadata') or {}).get('exit'), 'time': state.get('time', {})})
    return {'run': run, 'tools': tools, 'changes': changes}


def agent_file(runner, run_id: str, path: str) -> dict:
    run = runner.store.get_run(run_id)
    if not run or run['provider'] != 'opencode' or not run['details'].get('baseline'):
        raise ValueError('Agent checkout is not ready')
    worktree = (runner.directory / run_id / 'worktree').resolve()
    target = safe_path(worktree, path)
    relative = target.relative_to(worktree).as_posix()
    current = editor_file(worktree, relative) if target.exists() else {'content': '', 'read_only': True, 'deleted': True}
    result = subprocess.run(['git', '-C', str(worktree), 'show', run['details']['baseline'] + ':' + relative],
                            capture_output=True, timeout=5)
    raw = result.stdout if result.returncode == 0 else b''
    if len(raw) > MAX_FILE_BYTES or b'\0' in raw:
        raise ValueError('This file cannot be shown in the text diff viewer')
    return {'path': relative, 'before': raw.decode('utf-8', errors='replace'), 'after': current['content'],
            'reason': current.get('reason'), 'run_id': run_id, 'read_only': True}


def browse_projects(path: str = '') -> dict:
    target = Path(path).expanduser().resolve() if path else Path.home()
    if not target.is_dir():
        raise ValueError('Choose an existing folder')
    folders = []
    for child in sorted(target.iterdir(), key=lambda item: item.name.casefold()):
        if child.name.startswith('.') or not child.is_dir():
            continue
        folders.append({'name': child.name, 'path': str(child.resolve()), 'repository': (child / '.git').exists()})
    return {'path': str(target), 'parent': str(target.parent), 'folders': folders[:500], 'truncated': len(folders) > 500}
