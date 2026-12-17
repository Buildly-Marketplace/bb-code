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
    hints = (
        [foreign_keys(root, diagnostic)] if "foreign key" in diagnostic.lower() else []
    )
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
            if not re.search(
                r"\b" + re.escape(name.replace("-", "_")) + r"\b", diagnostic
            ):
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
                        decl = re.match(r"^(\s*)pub (?:async )?fn (\w+)", line)
                        if decl and (
                            not decl[1]
                            or re.search(r"\b" + re.escape(decl[2]) + r"\b", diagnostic)
                        ):
                            hints.append(line.split("{")[0].strip()[:160])
                        if len(hints) >= 16 or index >= 4000:
                            break
                break
            if len(hints) >= 16:
                break
    return "\n".join(hints[:16] + parts[:20])[:2100]


def peer_import(path, code, diagnostic):
    """Try a unique sibling alias matching a compiler-rejected Rust import."""
    if path.suffix != ".rs":
        return None
    # rustc can suggest several missing types in one diagnostic. Restrict
    # automatic additions to explicit std paths, scoped to the generated fn.
    if re.match(r"^(?:pub )?fn \w+", code) and "{" in code and "error[E" in diagnostic:
        imports = sorted(
            set(re.findall(r"(?m)^\s*\d+ \+ (use std::(?:\w+::)+\w+;)$", diagnostic))
        )
        missing = [item for item in imports if item not in code]
        if missing:
            return code.replace("{", "{\n" + "\n".join(missing) + "\n", 1)
    match = re.search(r"unresolved import `(\w+)::(\w+)`", diagnostic)
    if not match:
        return None
    crate, symbol = match.groups()
    old = f"use {crate}::{symbol};"
    if code.count(old) != 1:
        return None
    pattern = rf"(?m)^use {crate}::\w+ as {symbol};$"
    candidates = set()
    for sibling in sorted(path.parent.glob("*.rs"))[:60]:
        if (
            sibling != path
            and not sibling.is_symlink()
            and sibling.is_file()
            and sibling.stat().st_size <= 128000
        ):
            candidates.update(re.findall(pattern, sibling.read_text(errors="replace")))
    if len(candidates) == 1:
        return code.replace(old, candidates.pop())
    return None


def signatures(text, goal):
    """Keep only referenced Rust function declarations from verified code."""
    matches = re.finditer(r"(?m)^(?:pub )?fn (\w+)\b[^{;]{1,420}\{", text)
    return "\n".join(
        " ".join(m[0][:-1].split())
        for m in matches
        if re.search(r"\b" + re.escape(m[1]) + r"\b", goal)
    )[:1400]


def foreign_keys(root, diagnostic):
    """Read simple inline foreign key declarations without exposing row values."""
    directory = root / "migrations"
    if (
        "foreign key" not in diagnostic.lower()
        or directory.is_symlink()
        or not directory.is_dir()
    ):
        return ""
    result = []
    for path in sorted(directory.glob("*.sql"))[:25]:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 128000:
            continue
        sql = path.read_text(errors="replace")
        sql = re.sub(r"(?s)/\*.*?\*/|--[^\n]*|'(?:''|[^'])*'", " ", sql)
        for table, body in re.findall(
            r"(?is)\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s*\(([^;]+)", sql
        ):
            for col, constraints, parent, key in re.findall(
                r"(?i)(?:^|,)\s*(\w+)\s+\w+\s+([^,]*?)\bREFERENCES\s+(\w+)\s*\(\s*(\w+)\s*\)",
                body,
            ):
                required = (
                    " NOT NULL" if re.search(r"(?i)\bNOT\s+NULL\b", constraints) else ""
                )
                result.append(f"{table}.{col}{required} references {parent}.{key}")
                if len(result) >= 18:
                    break
    return "\n".join(result)[:1000]
