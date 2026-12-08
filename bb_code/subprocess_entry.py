"""Use the same internal workers in a Python checkout and a frozen app."""
import sys


def worker_command(module: str) -> list[str]:
    if getattr(sys, 'frozen', False):
        return [sys.executable, '--bb-internal', module]
    if module == 'bb_code.process_guard':
        from pathlib import Path
        return [sys.executable, str(Path(__file__).with_name('process_guard.py'))]
    return [sys.executable, '-m', module]


def project_python(root) -> str:
    """Project tooling must not accidentally re-enter the frozen backend CLI."""
    from pathlib import Path
    import os
    import shutil
    if not getattr(sys, 'frozen', False):
        return sys.executable
    for name in ('.venv/bin/python', 'venv/bin/python'):
        candidate = Path(root) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    candidate = shutil.which('python3')
    if candidate:
        return candidate
    raise FileNotFoundError('Install project Python dependencies in .venv to run Python tests.')
