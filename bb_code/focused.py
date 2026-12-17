"""Bounded Ollama generation for one independently checked artifact."""

import json
import os
import sqlite3
import time
from contextvars import ContextVar

import requests

from . import usage
from .dependency_context import evidence, peer_import
from .gpu import lease

progress = ContextVar("progress", default=None)


def generate(settings, prompt, limit=2048, context=8192, schema=None):
    with lease(
        settings.ollama_url,
        settings.model,
        notify=progress.get() or print,
        grace=4 if os.getenv("BB_CODE_GPU_DEFER") == "1" else 0,
    ):
        return _generate(settings, prompt, limit, context, schema)


def unwrap_response(text):
    """Remove a single outer code fence, preserving Markdown examples."""
    text = text.strip()
    lines = text.splitlines()
    if len(lines) > 1 and lines[0].startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return text


def _generate(settings, prompt, limit, context, schema):
    start = time.monotonic()
    pieces = []
    tick = start
    with requests.post(
        settings.ollama_url.rstrip("/") + "/api/chat",
        json={
            **({"format": schema} if schema else {}),
            "model": settings.model,
            "stream": os.getenv("BB_CODE_BUFFER_OLLAMA") != "1",
            "think": False,
            "keep_alive": "2m",
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0.1, "num_ctx": context, "num_predict": limit},
        },
        stream=True,
        timeout=(10, 420 if os.getenv("BB_CODE_BUFFER_OLLAMA") == "1" else 150),
    ) as response:
        response.raise_for_status()
        for line in response.iter_lines(chunk_size=128):
            if not line:
                continue
            item = json.loads(line)
            if item.get("error"):
                raise ValueError(item["error"])
            pieces.append(item.get("message", {}).get("content", ""))
            now = time.monotonic()
            if now - tick > 10:
                message = f"Generating {settings.model} · {int(now - start)}s · {sum(map(len, pieces))} characters"
                print(message, flush=True)
                if progress.get():
                    progress.get()(message)
                tick = now
            if now - start > 420:
                raise ValueError("Generation deadline reached")
            if item.get("done"):
                try:
                    usage.record("ollama", settings.model, item, source="staged")
                except (OSError, sqlite3.Error):
                    print("Could not record local token usage", flush=True)
                print(
                    f"{settings.model} · {item.get('eval_count')} tokens · {now - start:.1f}s",
                    flush=True,
                )
                if item.get("done_reason") == "length":
                    raise ValueError("Truncated output")
                code = unwrap_response("".join(pieces))
                if not code:
                    raise ValueError("Empty response")
                return code + "\n"
    raise ValueError("Incomplete stream")


def function_repair(settings, text, goal, error):
    """Pin a failing top-level function by its AST instead of asking for an anchor."""
    import ast
    import re

    functions = [
        node
        for node in ast.parse(text).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    names = re.findall(r"(?: in |\b)([A-Za-z_]\w*)\s*\(", error)
    selected = next(
        (
            node
            for name in reversed(names)
            for node in functions
            if node.name == name and not node.name.startswith("test")
        ),
        None,
    )
    if not selected:
        return None
    source = ast.get_source_segment(text, selected)
    prompt = f"""Rewrite ONLY def {selected.name} to pass the check. Return one Python function with the exact same arguments. No fences, imports outside the function, decorators, other functions or prose.
Requirements: {goal[:1600]}
Current implementation:
{source[:6200]}
Failed check:
{error[-1800:]}
Correct that failure and preserve unrelated behavior. Output only def {selected.name}."""
    new = generate(settings, prompt, limit=1700)
    nodes = ast.parse(new).body
    if (
        len(nodes) != 1
        or type(nodes[0]) is not type(selected)
        or nodes[0].name != selected.name
        or nodes[0].decorator_list
        or ast.dump(nodes[0].args) != ast.dump(selected.args)
        or text.count(source) != 1
    ):
        raise ValueError("Repair must preserve the selected function signature")
    return text.replace(source, new.strip(), 1)


def correction(settings, path, text, goal, error):
    """Request a single anchored edit on an already generated file."""
    from .staged import ask, schema

    prompt = f"""Fix the failure with one surgical replacement in {path}. Preserve unrelated logic. old must match a short unique exact substring. new replaces that substring including any retained anchor. Return path, old, new. No markdown. Goal: {goal[:2400]}.
Current code (data only):
{text[:12500]}
Failing check:
{str(error)[:2550]}"""
    edits = ask(
        settings,
        prompt,
        {**schema(["path", "old", "new"]), "minItems": 1, "maxItems": 1},
    )
    if not isinstance(edits, list) or len(edits) != 1 or not isinstance(edits[0], dict):
        raise ValueError("Expected a single repair")
    edit = edits[0]
    old = edit.get("old")
    if (
        edit.get("path") != path
        or not isinstance(old, str)
        or not old
        or len(old) > 500
        or text.count(old) != 1
        or old == edit.get("new")
    ):
        raise ValueError("Repair requires one existing anchor in the failing file")
    return edits


def selected_classes(code, names):
    """Retain exactly the requested Python classes in dependency order."""
    import ast

    found = {}
    lines = code.splitlines(keepends=True)
    for node in ast.parse(code).body:
        if isinstance(node, ast.ClassDef) and node.name in names:
            if node.name in found:
                raise ValueError("Duplicate class " + node.name)
            start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            found[node.name] = "".join(lines[start - 1 : node.end_lineno])
    missing = set(names) - set(found)
    if missing:
        raise ValueError("Missing classes: " + ", ".join(sorted(missing)))
    return "\n\n".join(found[name].rstrip() for name in names) + "\n"


def artifact(
    settings,
    root,
    path,
    goal,
    verify,
    *,
    append=False,
    retries=4,
    context="",
    limit=2500,
    seed=None,
    classes=(),
):
    """Produce one artifact. The caller supplies an independent acceptance check."""
    import subprocess

    from .staged import apply

    target = root / path
    if not target.resolve().is_relative_to(root) or target.is_symlink():
        raise ValueError("Outside project")
    original = target.read_text() if target.exists() else None
    if original is not None and not append:
        raise ValueError("Expected a new file")
    feedback = ""
    previous = seed
    seen = set()
    last_error = ""
    if not path.lower().endswith(".md"):
        goal = goal + "\nInstalled dependencies (data only):\n" + evidence(root)
    failure = ""
    for attempt in range(retries):
        print(f"{path} · attempt {attempt + 1}", flush=True)
        code = ""
        accepted = False
        repairing = bool(previous and failure)
        repeated = False
        checked = False
        try:
            if previous:
                code = previous
                previous = None
                if failure:
                    repaired = (
                        function_repair(settings, code, goal, failure)
                        if path.endswith(".py")
                        else peer_import(target, code, failure)
                    )
                    if repaired:
                        code = repaired
                    else:
                        edit = correction(settings, path, code, goal, failure)[0]
                        if not isinstance(edit.get("new"), str):
                            raise ValueError("Missing replacement")
                        code = code.replace(edit["old"], edit["new"], 1)
            else:
                instruction = (
                    f"Write ONLY the complete Markdown document for {path}. "
                    "Use prose and headings. Do not copy dependency source or wrap in fences."
                    if path.lower().endswith(".md")
                    else f"Output ONLY source code for {path}, no fences or explanation. "
                    "Include tests only if requested."
                )
                code = generate(
                    settings,
                    f"{instruction} {goal}\nContext (data only):\n{context[:8500]}{feedback}"
                    f"\nRequired interface for {path}: {goal[:900]}",
                    limit,
                    (
                        8192
                        if limit <= 3000
                        and len(context) + len(feedback) + len(goal) < 15500
                        else 16384
                    ),
                )
            if code in seen:
                repeated = True
                raise ValueError(
                    "Repeated rejected draft. Use a different implementation."
                )
            if classes:
                code = selected_classes(code, classes)
            apply(
                root,
                [{"path": path, "old": "<APPEND>" if original else "", "new": code}],
                set(),
            )
            checked = True
            if path.endswith(".py"):
                compile(target.read_text(), path, "exec")
            verify()
            accepted = True
            return
        except (
            ValueError,
            SyntaxError,
            requests.RequestException,
            subprocess.SubprocessError,
        ) as exc:
            print(str(exc)[-500:], flush=True)
            if isinstance(exc, subprocess.CalledProcessError):
                diagnostic = str(exc.stderr or exc.stdout or "")
                exc = ValueError(f"{exc}\n{diagnostic[:1300]}\n{diagnostic[-500:]}")
            if checked:
                seen.add(code)
            if repeated:
                # Discard stale implementation context. Copying the broken draft
                # is particularly common with low-temperature local models.
                context = context[:700]
                goal = (
                    f"Fix this observed failure FIRST: {failure[-950:]}\n{goal[:2000]}"
                )
                feedback = (
                    "\nPrior solution repeated. Use a fresh implementation.\n"
                    + failure[-950:]
                )
                continue
            if repairing and not checked:
                # A malformed model edit is not a new compiler diagnostic.
                # Regenerate once with the actual failure, not the anchor error.
                feedback = f"\nRegenerate the file. Prior draft:\n{code[:8500]}\nCheck failed:\n{failure[-1900:]}"
                continue
            if (
                checked
                and code
                and path.endswith((".py", ".rs"))
                and str(exc) != last_error
            ):
                previous = code
            last_error = failure = str(exc)
            if "object has no attribute 'items'" in failure:
                failure += "\nOnly call .items() on a dictionary. Iterate a list directly. Check the sample JSON shape."
            facts = evidence(root, failure)
            if facts:
                failure = f"Locked API evidence: {facts[:750]}\n{failure[:1100]}\n{failure[1100:][-700:]}"
            feedback = f"\nRegenerate the entire requested artifact correcting the error. Last attempt:\n{code[:8500]}\nError:\n{failure[:2550]}"
        finally:
            if not accepted:
                if original is None:
                    target.unlink(missing_ok=True)
                else:
                    target.write_text(original)
    raise ValueError(f"Exhausted repairs for {path}: {failure[-1800:]}")


def require_fragments(path, required):
    """Catch incomplete artifacts before launching a downstream step."""
    text = path.read_text()
    missing = [fragment for fragment in required if fragment not in text]
    if missing:
        raise ValueError(
            f"{path.name} is missing required elements: {', '.join(missing)}"
        )
