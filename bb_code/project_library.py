"""Machine-local project groups and explicit filesystem organization."""
from __future__ import annotations
import json
import os
from pathlib import Path
import threading
from uuid import uuid4
from .providers import data_directory
from .workspace import safe_path, SKIP

LOCK = threading.RLock()


def read():
    try:
        data = json.loads((data_directory() / 'project-library.json').read_text())
        return {'roots':data.get('roots', []), 'default':data.get('default', '')}
    except (OSError, ValueError):
        return {'roots':[], 'default':''}


def _write(data):
    path = data_directory() / 'project-library.json'
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2))
    temp.chmod(0o600)
    temp.replace(path)


def update(payload):
    with LOCK:
        data = read()
        action = payload.get('action', 'save')
        identifier = str(payload.get('id', ''))
        if action == 'remove':
            data['roots'] = [r for r in data['roots'] if r['id'] != identifier]
        elif action == 'default':
            if not any(r['id'] == identifier for r in data['roots']):
                raise ValueError('Project group not found')
            data['default'] = identifier
        elif action == 'save':
            raw = str(payload.get('path', '')).strip()
            if not raw: raise ValueError('Choose a folder')
            path = Path(raw).expanduser().resolve()
            if not path.is_dir(): raise ValueError('Choose an existing folder')
            label = str(payload.get('label', '')).strip() or path.name
            if len(label) > 100: raise ValueError('Group name is too long')
            existing = next((r for r in data['roots'] if r['id'] == identifier or r['path'] == str(path)), None)
            identifier = existing['id'] if existing else uuid4().hex
            item = {'id':identifier, 'label':label, 'path':str(path)}
            data['roots'] = [r for r in data['roots'] if r['id'] != identifier] + [item]
            if not data['default'] or payload.get('default'): data['default'] = identifier
        else: raise ValueError('Unknown group action')
        if not any(r['id'] == data['default'] for r in data['roots']):
            data['default'] = data['roots'][0]['id'] if data['roots'] else ''
        _write(data)
        return data


def _scope(root, scope):
    path = Path(scope).expanduser().resolve() if scope else root.resolve()
    if path != root.resolve() and not any(Path(r['path']) == path for r in read()['roots']):
        raise ValueError('Choose the current project or a saved project group')
    return path


def _target(base, relative):
    if not relative or Path(relative).is_absolute(): raise ValueError('Enter a relative path')
    target = safe_path(base, relative)
    if target == base or any(p in SKIP for p in target.relative_to(base).parts):
        raise ValueError('Cannot change the root or an excluded folder')
    cursor = base
    for part in Path(relative).parts:
        cursor = cursor / part
        if cursor.is_symlink(): raise ValueError('Cannot organize symbolic links')
    return target


def organize(root: Path, payload):
    with LOCK:
        base = _scope(root, str(payload.get('scope', '')))
        action = payload.get('action')
        target = _target(base, str(payload.get('path', '')).strip())
        if action == 'mkdir':
            target.mkdir(parents=True, exist_ok=False)
            return {'path':str(target), 'relative':target.relative_to(base).as_posix()}
        if action != 'move': raise ValueError('Unknown folder action')
        destination = _target(base, str(payload.get('destination', '')).strip())
        if not target.exists(): raise ValueError('Source does not exist')
        if destination.exists(): raise ValueError('Destination already exists; nothing was overwritten')
        if not destination.parent.is_dir(): raise ValueError('Create the destination folder first')
        if target.is_dir() and destination.is_relative_to(target): raise ValueError('Cannot move a folder into itself')
        if root.resolve().is_relative_to(target): raise ValueError('Cannot move the open project or its parent')
        if any(Path(r['path']).is_relative_to(target) for r in read()['roots']):
            raise ValueError('Cannot move a saved project group; update its location separately')
        _rename_exclusive(target, destination)
        return {'path':str(destination), 'relative':destination.relative_to(base).as_posix(), 'previous':str(target)}


def _rename_exclusive(source, destination):
    """Atomic no-replace rename, including when another process creates the target."""
    import ctypes
    import errno
    import sys
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(os.fsencode(source), os.fsencode(destination), 0x4)  # RENAME_EXCL
    elif sys.platform.startswith('linux') and hasattr(libc, 'renameat2'):
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1)  # RENAME_NOREPLACE
    else:
        raise ValueError('Atomic moves are not supported on this platform')
    if result:
        code = ctypes.get_errno()
        if code in (errno.EEXIST, errno.ENOTEMPTY):
            raise ValueError('Destination already exists; nothing was overwritten')
        raise OSError(code, os.strerror(code))


def initialize_project(folder: Path, *, create: bool) -> Path:
    """Create a private local Git workspace without touching existing history."""
    from .opencode_runner import git

    if folder.is_symlink():
        raise ValueError('Choose a real directory, not a symbolic link.')
    root = folder.resolve()
    with LOCK:
        if create and root.exists():
            raise ValueError('That folder already exists. Open it or initialize it separately.')
        base = root.parent if create else root
        if not base.is_dir():
            raise ValueError('Choose an existing parent folder.')
        if any(os.path.lexists(p / '.git') for p in (base, *base.parents)):
            raise ValueError('Already inside a Git repository. Open its root or choose a different location.')
        if any(os.environ.get(k) for k in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE')):
            raise ValueError('Clear the Git directory and index overrides before initializing a repository.')
        if (base / 'HEAD').is_file() and (base / 'objects').is_dir():
            raise ValueError('Choose a folder outside the bare repository.')
        if create:
            root.mkdir()
        try:
            git(root, 'init', '--quiet', '--initial-branch=main')
            info = root / '.git/info'
            info.mkdir(exist_ok=True)
            with (info / 'exclude').open('a', encoding='utf-8') as exclude:
                exclude.write('\n# Buildly Code local workspace\n/.bb/\n')
        except (OSError, ValueError):
            if create:
                try:
                    root.rmdir()  # Only remove an empty directory created by this call.
                except OSError:
                    pass
            raise
        return root
