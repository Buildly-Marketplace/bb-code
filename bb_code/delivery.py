"""Break a trusted, new-file feature into independently checked local steps."""

from __future__ import annotations

import ast
import json
import hashlib
import re
import subprocess
import tempfile
from pathlib import Path

from . import focused
from .dependency_context import evidence
from .settings import resolve_settings
from .providers import data_directory


def validate_paths(outputs):
    if not 1 <= len(outputs) <= 20 or len(set(outputs)) != len(outputs):
        raise ValueError("Expected 1–20 distinct new files")
    for path in outputs:
        if not re.fullmatch(r"[\w-]+(?:/[\w-]+)*(?:\.[\w-]+)+", path):
            raise ValueError(f"Unsafe output path {path}")


def plan(settings, brief, outputs):
    validate_paths(outputs)
    schema = {
        "type": "array",
        "minItems": len(outputs),
        "maxItems": len(outputs),
        "items": {
            "type": "object",
            "required": ["path", "goal"],
            "additionalProperties": False,
            "properties": {
                "path": {"type": "string", "enum": outputs},
                "goal": {"type": "string"},
            },
        },
    }
    prompt = (
        "Decompose into one small implementation task per listed output. "
        "Order prerequisites first. Use at most 20 words per goal. Specify essential behavior. "
        "Do not include commands. Use each path exactly once.\n"
        + json.dumps(outputs)
        + "\n"
        + brief
    )
    rows = json.loads(focused.generate(settings, prompt, limit=2200, schema=schema))
    if not isinstance(rows, list):
        raise ValueError("Expected a task array")
    goals = {}
    for row in rows:
        if (
            isinstance(row, dict)
            and row.get("path") in outputs
            and isinstance(row.get("goal"), str)
            and row["goal"].strip()
        ):
            goals.setdefault(row["path"], row["goal"][:1200])
    # A model may repeat or omit a path. Never lose an approved deliverable.
    for path in outputs:
        goals.setdefault(path, f"Implement the requirements for {path}.")
    return goals


def contract(brief, path):
    """Pin named interfaces and compact data shapes next to the generation request."""
    relevant = []
    for line in brief.splitlines():
        if line.startswith((path + ":", Path(path).name + ":")):
            relevant.append(line)
        if line.startswith("{"):
            try:
                example = json.loads(line)
            except ValueError:
                continue
            for key, value in example.items():
                if isinstance(value, dict) and value:
                    first = next(iter(value))
                    relevant.append(
                        f"{key} maps {first!r} directly to "
                        f"{type(value[first]).__name__} {str(value[first])[:130]}"
                    )
    return "\n".join(relevant)[:1800]


def step_brief(brief, path):
    """Keep global constraints and the active file's requirements on small models."""
    selected = []
    for line in brief.splitlines():
        match = re.match(r"^([\w.*/-]+\.\w+): ", line)
        if match and not (Path(path).match(match[1]) or Path(path).name == match[1]):
            continue
        selected.append(line)
    return "\n".join(selected)


def interface(path):
    if path.suffix == ".py":
        tree = ast.parse(path.read_text())
        return "\n".join(
            f"{node.name}({ast.unparse(node.args)})"
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        )
    return path.read_text()[:1800]


def repair(settings, root, path, goal, diagnostic, verify):
    """Repair a failed candidate, preserving the exact previous file on failure."""
    target = root / path
    if (
        target.resolve() != target
        or not target.is_file()
        or not target.is_relative_to(root)
    ):
        raise ValueError("Expected an ordinary file within the candidate")
    original = target.read_text()
    with tempfile.TemporaryDirectory(dir=root) as directory:
        backup = Path(directory) / "previous"
        target.replace(backup)
        try:
            focused.artifact(
                settings,
                root,
                path,
                f"Fix the following failed check while preserving passing behavior. {diagnostic[-1700:]}\n{goal}",
                verify,
                context="Previous file:\n" + original[:8000],
                retries=5,
                limit=3000,
            )
            target.chmod(backup.stat().st_mode & 0o777)
        except BaseException:
            backup.replace(target)
            raise


def deliver(root: Path, brief: str, outputs: list[str], check: list[str], resume=False):
    root = root.resolve()
    settings = resolve_settings(root)
    if settings.provider != "ollama" or not check or not brief.strip():
        raise ValueError("A local Ollama profile, task and trusted check are required")
    for path in outputs:
        target = root / path
        if target.resolve() != target or not target.resolve().is_relative_to(root):
            raise ValueError("Unsafe target")
        if target.exists() and not resume:
            raise ValueError(
                f"{path} already exists. Use a clean candidate or --resume."
            )
    validate_paths(outputs)
    key = hashlib.sha256(
        json.dumps(
            [str(root), settings.model, settings.ollama_url, brief, outputs, check]
        ).encode()
    ).hexdigest()
    cache = data_directory() / "delivery-plans"
    cache.mkdir(mode=0o700, exist_ok=True)
    snapshot = cache / (key + ".json")
    goals = None
    if resume and snapshot.is_file() and not snapshot.is_symlink():
        try:
            saved = json.loads(snapshot.read_text())
            if (
                isinstance(saved, dict)
                and set(saved) == set(outputs)
                and all(isinstance(v, str) and len(v) <= 1200 for v in saved.values())
            ):
                goals = saved
        except (ValueError, OSError):
            pass
    if not goals:
        goals = plan(settings, brief, outputs)
        with tempfile.NamedTemporaryFile(mode="w", dir=cache, delete=False) as tmp:
            json.dump(goals, tmp)
        Path(tmp.name).replace(snapshot)
    for name, goal in goals.items():
        goals[name] = contract(brief, name) + "\n" + goal
    print("Plan:", " → ".join(goals), flush=True)

    def verify(name):
        result = subprocess.run(
            [*check, name],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
            errors="replace",
        )
        if result.returncode:
            # A nested test runner may append a long wrapper traceback after
            # the first actionable assertion. Retain both ends.
            diagnostic = result.stderr + "\n" + result.stdout
            if len(diagnostic) > 2700:
                diagnostic = diagnostic[:1500] + "\n…\n" + diagnostic[-1200:]
            raise ValueError(f"Check failed for {name}\n" + diagnostic)
        print("PASS", name, flush=True)

    context = evidence(root)
    verified = []
    for i, (path, goal) in enumerate(goals.items(), 1):
        print(f"Step {i}/{len(goals)} · {path}", flush=True)
        target = root / path
        goal = (
            "Verified files and callable signatures: "
            + "; ".join(verified)[-650:]
            + "\n"
            + goal
        )
        if target.exists():
            if not resume:
                raise ValueError(f"Unexpected file {path}")
            try:
                verify(path)
            except ValueError as error:
                repair(
                    settings,
                    root,
                    path,
                    goal + "\n" + step_brief(brief, path),
                    str(error),
                    lambda: verify(path),
                )
        else:
            focused.artifact(
                settings,
                root,
                path,
                f"Implement only {path}. {goal}\n"
                f"Binding project contract (overrides generated plan):\n{step_brief(brief,path)}",
                lambda: verify(path),
                context=contract(brief, path) + "\n" + context[-3400:],
                limit=3000,
                retries=5,
            )
        summary = interface(target)
        verified.append(path + (" " + summary[:220] if path.endswith(".py") else ""))
        context += f"\nVerified interface {path}:\n{summary[:1800]}"
    # Only an explicit marker from the trusted check may select an output.
    for attempt in range(3):
        try:
            verify("--all")
            break
        except ValueError as error:
            marker = re.search(r"(?m)^BCODE_REPAIR: (\S+)$", str(error))
            if attempt == 2 or not marker or marker[1] not in goals:
                raise
            path = marker[1]
            repair(
                settings,
                root,
                path,
                goals[path] + "\n" + step_brief(brief, path),
                str(error),
                lambda: verify(path),
            )


def milestones(task):
    """Turn a multi-part desktop request into ordered checkable work items."""
    bullets = re.split(r"(?m)^\s*(?:[-*]|\d+[.)])\s+", task)
    if len(bullets) >= 3:
        items = bullets[1:]
    else:
        items = re.split(r"\s*(?:;|\band then\b|,\s*then\b)\s*", task, flags=re.I)
    return (
        [item.strip()[:600] for item in items if item.strip()][:16]
        if len(items) > 1
        else []
    )
