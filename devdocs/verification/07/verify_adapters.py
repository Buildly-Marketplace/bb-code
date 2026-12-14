"""Re-evaluate independently generated adapters inside the complete reporting feature."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

app = Path(sys.argv[1])
for directory in sys.argv[3:]:
    candidate = Path(directory)
    with tempfile.TemporaryDirectory(prefix="bcode-report-") as folder:
        dest = Path(folder)
        shutil.copytree(
            app,
            dest,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(
                ".*", "*.sqlite3", "__pycache__", "staticfiles", "*.egg-info"
            ),
        )
        shutil.copyfile(candidate / "grants/adapter.py", dest / "grants/adapter.py")
        print(candidate.name, flush=True)
        result = subprocess.run(
            [sys.argv[2], "-m", "pytest", "-q", "--disable-warnings", "--tb=short"],
            cwd=dest,
            check=False,
            text=True,
            capture_output=True,
            timeout=180,
        )
        print(result.stdout[-1500:], result.stderr[-200:], flush=True)
