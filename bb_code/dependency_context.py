"""Bounded dependency evidence from project manifests and locked Cargo sources."""

import re
from pathlib import Path


def evidence(root, diagnostic=""):
    parts = []
    for name in ("Cargo.toml", "pyproject.toml", "requirements.txt", "package.json"):
        path = root / name
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 128000:
            continue
        for line in path.read_text(errors="replace").splitlines():
            if re.search(r"(?i)https?:|git\+|password|token|secret|://|@|[\\/]", line):
                continue
            if re.search(r"\d+\.\d|[=~^>]\s*[\"']?\d", line):
                parts.append(line.strip()[:140])
    hints = []
    lock = root / "Cargo.lock"
    if (
        diagnostic
        and lock.is_file()
        and not lock.is_symlink()
        and lock.stat().st_size < 2000000
    ):
        import tomllib

        try:
            packages = tomllib.loads(lock.read_text()).get("package", [])
        except (ValueError, OSError):
            packages = []
        if not isinstance(packages, list):
            packages = []
        for package in packages:
            if not isinstance(package, dict):
                continue
            name, version = package.get("name", ""), package.get("version", "")
            if not isinstance(name, str) or not isinstance(version, str):
                continue
            if not re.fullmatch(r"[\w-]+", name) or not re.fullmatch(
                r"[\w.+-]+", version
            ):
                continue
            if name.replace("-", "_") not in diagnostic:
                continue
            hints.append(f"{name} locked at {version}")
            registry = Path.home() / ".cargo/registry/src"
            for lib in registry.glob(f"*/{name}-{version}/src/lib.rs"):
                if lib.is_symlink() or not lib.resolve().is_relative_to(
                    registry.resolve()
                ):
                    continue
                with lib.open(errors="replace") as handle:
                    for index, line in enumerate(handle):
                        if re.match(r"^pub (?:async )?fn \w+", line):
                            hints.append(line.split("{")[0].strip()[:160])
                        if len(hints) >= 16 or index >= 4000:
                            break
                break
            if len(hints) >= 16:
                break
    return "\n".join(hints[:16] + parts[:20])[:2100]
