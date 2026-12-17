"""Break a trusted, new-file feature into independently checked local steps."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import focused, sections, task_graph
from .dependency_context import evidence
from .providers import data_directory
from .settings import resolve_settings


def validate_paths(outputs: list[str]) -> None:
    if not 1 <= len(outputs) <= 20 or len(set(outputs)) != len(outputs):
        raise ValueError("Expected 1–20 distinct new files")
    for path in outputs:
        if not re.fullmatch(r"[\w-]+(?:/[\w-]+)*(?:\.[\w-]+)+", path):
            raise ValueError(f"Unsafe output path {path}")


def plan(
    settings: object, brief: str, outputs: list[str], edges: dict[str, list[str]] | None = None
) -> dict[str, str]:
    validate_paths(outputs)
    schema = {
        "type": "array",
        "minItems": len(outputs),
        "maxItems": len(outputs),
        "items": {
            "type": "object",
            "required": ["path", "goal", "needs", "checks"],
            "additionalProperties": False,
            "properties": {
                "path": {"type": "string", "enum": outputs},
                "goal": {"type": "string"},
                "needs": {
                    "type": "array",
                    "items": {"type": "string", "enum": outputs},
                    "maxItems": len(outputs) - 1,
                },
                "checks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 3,
                },
            },
        },
    }
    prompt = (
        "Decompose into one small implementation task per listed output. "
        "List direct prerequisite output paths in needs, never self. Independent tasks use []. Tests precede implementation. Documentation depends on the interface it describes. Break each goal into 1-3 concrete behavioral acceptance checks. "
        "Do not include commands. Use each path exactly once.\n"
        + json.dumps(outputs)
        + "\n"
        + brief
    )
    rows = json.loads(focused.generate(settings, prompt, limit=2200, schema=schema))
    if not isinstance(rows, list):
        raise ValueError("Expected a task array")  # noqa: TRY004 - invalid model output is retryable
    goals = {}
    graph = {}
    for row in rows:
        if (
            isinstance(row, dict)
            and row.get("path") in outputs
            and isinstance(row.get("goal"), str)
            and row["goal"].strip()
        ):
            name = row["path"]
            if name in goals:
                continue
            checks = row.get("checks", [])
            if not isinstance(checks, list) or not all(isinstance(c, str) for c in checks):
                raise ValueError("Invalid acceptance checks")
            goals[name] = (row["goal"] + " " + " ".join("Check: " + c for c in checks))[
                :1200
            ].strip()
            graph[name] = row.get("needs", [])
    # A model may repeat or omit a path. Never lose an approved deliverable.
    for path in outputs:
        goals.setdefault(path, f"Implement the requirements for {path}.")
        graph.setdefault(path, [])
    # A design file describing a named deliverable requires its verified interface.
    for name in outputs:
        if name.endswith(".md") and isinstance(graph[name], list):
            for line in brief.splitlines():
                if line.startswith((name + ":", Path(name).name + ":")):
                    for source in outputs:
                        if (
                            not source.endswith(".md")
                            and source not in graph[name]
                            and re.search(
                                r"(?<![\w./-])" + re.escape(source) + r"(?![\w/-]|\.\w)", line
                            )
                        ):
                            graph[name].append(source)
    result = task_graph.ordered(goals, graph)
    if edges is not None:
        edges.update(graph)
    return result


def contract(brief: str, path: str) -> str:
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


def step_brief(brief: str, path: str) -> str:
    """Keep global constraints and the active file's requirements on small models."""
    selected = []
    for line in brief.splitlines():
        match = re.match(r"^([\w.*/-]+\.\w+): ", line)
        if match and not (Path(path).match(match[1]) or Path(path).name == match[1]):
            continue
        selected.append(line)
    return "\n".join(selected)


def interface(path: Path) -> str:
    if path.suffix == ".py":
        tree = ast.parse(path.read_text())
        return "\n".join(
            f"{node.name}({ast.unparse(node.args)})"
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        )
    return path.read_text()[:1800]


def repair(
    settings: object, root: Path, path: str, goal: str, diagnostic: str, verify: Callable[[], None]
) -> None:
    """Repair a failed candidate, preserving the exact previous file on failure."""
    target = root / path
    if target.resolve() != target or not target.is_file() or not target.is_relative_to(root):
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


def deliver(
    root: Path, brief: str, outputs: list[str], check: list[str], resume: bool = False
) -> None:
    root = root.resolve()
    settings = resolve_settings(root)
    if settings.provider != "ollama" or not check or not brief.strip():
        raise ValueError("A local Ollama profile, task and trusted check are required")
    for path in outputs:
        target = root / path
        if target.resolve() != target or not target.resolve().is_relative_to(root):
            raise ValueError("Unsafe target")
        if target.exists() and not resume:
            raise ValueError(f"{path} already exists. Use a clean candidate or --resume.")
    validate_paths(outputs)
    key = hashlib.sha256(
        json.dumps([str(root), settings.model, settings.ollama_url, brief, outputs, check]).encode()
    ).hexdigest()
    cache = data_directory() / "delivery-plans"
    cache.mkdir(mode=0o700, exist_ok=True)
    snapshot = cache / (key + ".json")
    goals = None
    edges = {}
    if resume and snapshot.is_file() and not snapshot.is_symlink():
        try:
            cached = json.loads(snapshot.read_text())
            saved = cached.get("goals") if isinstance(cached, dict) else None
            if (
                isinstance(saved, dict)
                and set(saved) == set(outputs)
                and all(isinstance(v, str) and len(v) <= 1200 for v in saved.values())
                and isinstance(cached.get("edges"), dict)
            ):
                goals = task_graph.ordered(saved, cached["edges"])
                edges = cached["edges"]
        except (ValueError, OSError):
            pass
    if not goals:
        try:
            goals = plan(settings, brief, outputs, edges)
        except ValueError as exc:
            print("Replanning", str(exc)[:200], flush=True)
            goals = plan(
                settings, brief + "\nCorrect invalid plan: " + str(exc)[:200], outputs, edges
            )
        with tempfile.NamedTemporaryFile(mode="w", dir=cache, delete=False) as tmp:
            json.dump({"goals": goals, "edges": edges}, tmp)
        Path(tmp.name).replace(snapshot)
    for name, goal in goals.items():
        goals[name] = contract(brief, name) + "\n" + goal
    print("Plan:", " → ".join(goals), flush=True)

    def verify(name: str) -> None:
        for output in goals if name == "--all" else [name]:
            if sections.contracts(brief, output):
                sections.validate(brief, output, (root / output).read_text())
        result = subprocess.run(
            [*check, name],
            cwd=root,
            check=False,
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

    def repair_step(path: str, error: ValueError) -> None:
        context = task_graph.dependencies(root, path, edges, interface)
        repair(
            settings,
            root,
            path,
            goals[path] + "\n" + step_brief(brief, path) + "\n" + context,
            str(error),
            lambda: verify(path),
        )

    context = evidence(root)
    verified = []
    for i, (path, goal) in enumerate(goals.items(), 1):
        print(f"Step {i}/{len(goals)} · {path}", flush=True)
        target = root / path
        prerequisites = task_graph.dependencies(root, path, edges, interface)
        print("Needs", edges[path], "Goal", goal[:350], flush=True)
        goal = "Verified files and callable signatures: " + "; ".join(verified)[-650:] + "\n" + goal
        if target.exists():
            if not resume:
                raise ValueError(f"Unexpected file {path}")
            try:
                verify(path)
            except ValueError as error:
                repair_step(path, error)
        elif sections.contracts(brief, path):
            sections.compose(
                settings, root, path, brief, lambda path=path: verify(path), context=prerequisites
            )
        else:
            focused.artifact(
                settings,
                root,
                path,
                f"Implement only {path}. {goal}\n"
                f"Binding project contract (overrides generated plan):\n{step_brief(brief, path)}",
                lambda path=path: verify(path),
                context=prerequisites + "\n" + contract(brief, path) + "\n" + context[-3200:],
                limit=3000,
                retries=5,
            )
        summary = interface(target)
        verified.append(path + (" " + summary[:220] if path.endswith(".py") else ""))
        context += f"\nVerified interface {path}:\n{summary[:1800]}"
    # Only an explicit marker from the trusted check may select an output.
    backups: dict[str, tuple[bytes, int]] = {}
    try:
        for attempt in range(3):
            try:
                verify("--all")
                return
            except ValueError as error:
                marker = re.search(r"(?m)^BCODE_REPAIR: (\S+)$", str(error))
                if attempt == 2 or not marker or marker[1] not in goals:
                    raise
                path = marker[1]
                impacted = task_graph.affected(path, goals, edges)
                print("Repair scope", impacted, flush=True)
                for item in impacted:
                    target = root / item
                    if target.resolve() != target or not target.is_file():
                        raise ValueError("Unsafe repair target")
                    if item not in backups:
                        backups[item] = (target.read_bytes(), target.stat().st_mode)
                repair_step(path, error)
                for item in impacted[1:]:
                    try:
                        verify(item)
                    except ValueError as failure:
                        repair_step(item, failure)
    except BaseException:
        for item, (content, mode) in backups.items():
            target = root / item
            if target.resolve() == target and not target.is_symlink():
                with tempfile.TemporaryDirectory(dir=target.parent) as directory:
                    previous = Path(directory) / "original"
                    previous.write_bytes(content)
                    previous.chmod(mode & 0o777)
                    previous.replace(target)
        raise


def milestones(task: str) -> list[str]:
    """Turn a multi-part desktop request into ordered checkable work items."""
    bullets = re.split(r"(?m)^\s*(?:[-*]|\d+[.)])\s+", task)
    if len(bullets) >= 3:
        items = bullets[1:]
    else:
        items = re.split(r"\s*(?:;|\band then\b|,\s*then\b)\s*", task, flags=re.IGNORECASE)
    return [item.strip()[:600] for item in items if item.strip()][:16] if len(items) > 1 else []
