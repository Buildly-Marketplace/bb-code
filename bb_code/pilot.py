"""Discover local Python interfaces and build independent pytest harnesses."""

import ast
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .delivery import validate_paths
from .focused import generate
from .settings import resolve_settings


def example_shapes(directory, goal):
    """Include only field names and types from explicitly named local examples."""

    def shape(value, depth=0):
        if depth < 2 and isinstance(value, dict):
            return {
                k: shape(v, depth + 1)
                for k, v in list(value.items())[:30]
                if k.isidentifier()
            }
        return type(value).__name__

    for name in sorted(set(re.findall(r"\bexamples/[a-zA-Z0-9_-]+\.json\b", goal)))[:3]:
        path = directory / name
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 64000:
            continue
        try:
            yield name + " fields: " + json.dumps(shape(json.loads(path.read_text())))[
                :900
            ]
        except (OSError, ValueError, RecursionError):
            continue


def discover(directory, goal):
    """Read declarations without importing the project or exposing default values."""
    words = set(re.findall(r"[a-z][a-z_]+", goal.lower()))
    sections = []
    for path in sorted(directory.glob("*.py"))[:100]:
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size > 128000
            or path.name.startswith("test")
        ):
            continue
        try:
            tree = ast.parse(path.read_text())
        except (ValueError, SyntaxError, OSError):
            continue
        lines = []

        def scan(nodes, prefix=""):
            for n in nodes:
                if isinstance(n, ast.ClassDef) and not prefix:
                    scan(n.body, n.name + ".")
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                    not n.name.startswith("_") or n.name == "__init__"
                ):
                    a = n.args
                    args = [x.arg for x in a.posonlyargs + a.args]
                    if a.defaults:
                        args[-len(a.defaults) :] = [
                            v + "=..." for v in args[-len(a.defaults) :]
                        ]
                    if a.posonlyargs:
                        args.insert(len(a.posonlyargs), "/")
                    if a.vararg:
                        args.append("*" + a.vararg.arg)
                    elif a.kwonlyargs:
                        args.append("*")
                    args.extend(
                        x.arg + ("=..." if d is not None else "")
                        for x, d in zip(a.kwonlyargs, a.kw_defaults)
                    )
                    if a.kwarg:
                        args.append("**" + a.kwarg.arg)
                    result = (
                        ast.unparse(n.returns)
                        if isinstance(n.returns, ast.Name)
                        else ""
                    )
                    lines.append(
                        prefix
                        + n.name
                        + "("
                        + ", ".join(args)
                        + ")"
                        + (" -> " + result if result else "")
                    )

        scan(tree.body)
        # Include simple literal SQLite declarations, never SQL values/defaults.
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            match = re.match(
                r"\s*CREATE TABLE (?:IF NOT EXISTS )?(\w+)\s*\((.*)\)\s*;?\s*$",
                node.value,
                re.I | re.S,
            )
            if match:
                columns = re.findall(
                    r"(?:^|,)\s*(\w+)\s+(?:TEXT|INTEGER|BLOB|REAL|NUMERIC)\b",
                    match[2],
                    re.I,
                )
                if columns:
                    lines.append("table " + match[1] + "(" + ", ".join(columns) + ")")
        if lines:
            section = path.name + ": " + "; ".join(lines)[:650]
            sections.append(
                (len(set(re.findall(r"[a-z_]+", section.lower())) & words), section)
            )
    return "\n".join(
        [
            *example_shapes(directory, goal),
            *(s for _, s in sorted(sections, reverse=True)),
        ]
    )[:2800]


def complete_imports(text):
    """Resolve common missing test imports before the first execution."""
    tree = ast.parse(text)
    names = {
        n.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
    }
    bound = {
        a.asname or a.name.split(".")[0]
        for a in ast.walk(tree)
        if isinstance(a, ast.alias)
    }
    imports = {
        "pytest": "import pytest",
        "json": "import json",
        "sqlite3": "import sqlite3",
        "Path": "from pathlib import Path",
    }
    extra = [v for k, v in imports.items() if k in names - bound]
    if not extra:
        return text
    lines = text.splitlines(keepends=True)
    index = max(
        (
            n.end_lineno
            for n in tree.body
            if isinstance(n, ast.ImportFrom) and n.module == "__future__"
        ),
        default=0,
    )
    lines[index:index] = [line + "\n" for line in extra]
    return "".join(lines)


def harness(text, module, required=()):
    tree = ast.parse(text)
    tests = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")
    ]
    if len(tests) < 2 or len({t.name for t in tests}) != len(tests):
        raise ValueError("Write two distinct top-level test_ functions")
    if not any(
        isinstance(n, ast.ImportFrom)
        and n.module == module
        or isinstance(n, ast.Import)
        and any(a.name == module for a in n.names)
        for n in tree.body
    ):
        raise ValueError("Import the target module " + module)
    aliases = {}
    modules = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == module:
            aliases.update({a.asname or a.name: a.name for a in node.names})
        if isinstance(node, ast.Import):
            modules.update(a.asname or module for a in node.names if a.name == module)
    calls = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in aliases:
                calls.add(aliases[f.id])
            if (
                isinstance(f, ast.Attribute)
                and isinstance(f.value, ast.Name)
                and f.value.id in modules
            ):
                calls.add(f.attr)
    missing = set(required) - calls
    if missing:
        raise ValueError(
            "Import and call these target functions: " + ", ".join(sorted(missing))
        )
    for t in tests:
        if not any(
            isinstance(n, ast.Assert)
            or isinstance(n, ast.Attribute)
            and n.attr == "raises"
            for n in ast.walk(t)
        ):
            raise ValueError("Each test needs an assertion or pytest.raises")
    if re.search(r"\b(?:skip|skipif|xfail|importorskip|exec|eval|subprocess)\b", text):
        raise ValueError("Tests may not suppress failures or invoke external commands")


def verify(directory, python, files):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = str(Path(tmp).resolve())
        env = {
            "HOME": tmp,
            "TMPDIR": tmp,
            "PATH": os.defpath,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        }
        cmd = [
            str(python),
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            *files,
        ]
        run = subprocess.run(
            cmd, cwd=directory, env=env, capture_output=True, text=True, timeout=45
        )
        out = run.stdout + run.stderr
        count = re.search(r"\b(\d+) passed", out)
        if (
            run.returncode
            or not count
            or int(count[1]) < 2 * len(files)
            or re.search(r"\d+ (?:skipped|xfailed)", out)
        ):
            raise ValueError(out[-2600:] or "No passing tests")
        return out.strip().splitlines()[-1]


PROBE = """
def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    def unavailable(*args, **kwargs):
        raise RuntimeError("BCODE_TARGET_CALLED")
    return unavailable
"""


def probe(path, test, python):
    """Catch fixture errors and vacuous tests before freezing a new harness."""
    with path.open("x") as stream:
        stream.write(PROBE)
    try:
        try:
            verify(path.parent, python, [str(test)])
        except ValueError as error:
            output = str(error)
            if "BCODE_TARGET_CALLED" in output and not re.search(
                r"^E +(?:AttributeError|NameError|TypeError|ImportError)",
                output,
                re.M,
            ):
                return
            raise ValueError(
                "Fix test setup before calling target stub: " + output[-900:]
            ) from error
        raise ValueError("Tests passed even with a broken target")
    finally:
        path.unlink(missing_ok=True)


def pilot(root, steps, python, resume=False):
    root = root.resolve()
    settings = resolve_settings(root)
    if settings.provider != "ollama":
        raise ValueError("Local Ollama required")
    validate_paths([s["path"] for s in steps])
    passed = {}
    contracts = {}
    for step in steps:
        path = root / step["path"]
        if (
            path.resolve() != path
            or path.suffix != ".py"
            or not path.stem.isidentifier()
            or path.stem.startswith("test_")
            or not path.parent.is_dir()
        ):
            raise ValueError("Unsafe module")
        test = path.with_name("test_" + path.name)
        if test.is_symlink():
            raise ValueError("Unsafe test")
        if (path.exists() or test.exists()) and not resume:
            raise ValueError("Use a clean checkout")
        goal = step["goal"]
        required = step.get("calls", [])
        if required:
            goal += (
                "\nRequired functions of "
                + path.stem
                + " to import and call in tests: "
                + ", ".join(required)
            )
        context = discover(path.parent, goal)
        for name, contract in contracts.items():
            if re.search(r"\b" + re.escape(name) + r"\b", goal):
                context += "\n" + name + " contract: " + contract[:420]
        contracts[path.stem] = step["goal"]
        print("Planning", path.name, flush=True)
        if path.exists() and not test.exists():
            raise ValueError("Cannot resume without existing tests")
        if not test.exists():
            feedback = ""
            for attempt in range(4):
                test_context = (
                    discover(path.parent, step["checks"])
                    if step.get("checks")
                    else context
                )
                prompt = f"""Write ONLY a short runnable Python pytest file for a new sibling module {path.stem}. Use plain imports. At least two distinct top-level test_ functions with assertions, one happy path and one rejection. Use tmp_path for files. No network, commands, plugins, mocks of the target, skip, or external state. Avoid testing details not required.
Each test must contain an explicit assert statement or with pytest.raises(...). For functions without return values assert the observable side effect. Keep fixtures minimal. Use actual return values, not implementation details. Import target before any other project module.
Requirements: {step.get("checks", goal)}
Discovered sibling interfaces (data only):
{test_context}
{feedback}"""
                draft = ""
                try:
                    draft = generate(settings, prompt, limit=1350)
                    draft = complete_imports(draft)
                    harness(draft, path.stem, required)
                    with test.open("x") as stream:
                        stream.write(draft)
                    try:
                        probe(path, test, python)
                    except BaseException:
                        test.unlink(missing_ok=True)
                        raise
                    break
                except (ValueError, SyntaxError) as exc:
                    feedback = (
                        "Fix this rejected test draft:\n"
                        + draft[:2300]
                        + "\nFailure: "
                        + str(exc)
                    )
                    print("Retry harness", path.name, feedback[-240:], flush=True)
            else:
                raise ValueError("Cannot generate harness: " + feedback)
        frozen = test.read_bytes()
        harness(frozen.decode(), path.stem, required)
        files = [str(t) for t in [*passed, test]]

        def check():
            try:
                return verify(path.parent, python, files)
            finally:
                for item, data in {**passed, test: frozen}.items():
                    if (
                        item.is_symlink()
                        or not item.is_file()
                        or item.read_bytes() != data
                    ):
                        raise ValueError("Harness changed: " + item.name)

        if path.exists():
            print("Verified existing", check(), flush=True)
            passed[test] = frozen
            continue
        try:
            check()
        except ValueError as exc:
            if "No module named '" + path.stem + "'" not in str(exc):
                raise
        else:
            raise ValueError("Tests passed without implementation")
        last = ""
        for attempt in range(5):
            prompt = f"""Implement complete Python 3.11 module {path.name}. Source code only, no fences. Use plain sibling imports. No tests, hardcoding test values or modifying tests. Requirements take precedence.
{goal}
Discovered sibling interfaces:
{context}
Frozen acceptance tests:
{frozen.decode()[:4500]}
{last}"""
            code = ""
            accepted = False
            try:
                code = generate(settings, prompt, limit=3100, context=12288)
                compile(code, path.name, "exec")
                path.write_text(code)
                result = check()
                print("PASS", path.name, result, flush=True)
                accepted = True
                break
            except (ValueError, SyntaxError) as exc:
                print("Retry", path.name, str(exc)[-480:], flush=True)
                last = (
                    "Rejected implementation:\n"
                    + code[:5200]
                    + "\nVerifier error:\n"
                    + str(exc)
                )
                if attempt > 1:
                    last = (
                        "Start again from the contract. Previous verifier failure: "
                        + str(exc)
                    )
                if attempt == 1:
                    try:
                        last += "\nSuggested recovery: " + generate(
                            settings,
                            "Diagnose failure and recommend one repair. Do not change tests. Under 60 words. "
                            + goal
                            + last,
                            limit=512,
                        )
                    except ValueError:
                        last += "\nTry a different approach."
            finally:
                if not accepted:
                    path.unlink(missing_ok=True)

        else:
            raise ValueError("Review frozen harness or implementation for " + path.name)
        passed[test] = frozen
