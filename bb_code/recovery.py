"""Verified, bounded local edits in a disposable checkout."""

import re
import subprocess
from collections import Counter
from pathlib import Path

import requests

from . import focused
from .delivery import validate_paths
from .dependency_context import evidence, peer_import, signatures
from .integration import diagnose, generate_flow, validate_flow
from .settings import resolve_settings


def repair_line(settings: object, draft: str, failure: str, goal: str) -> str | None:
    """Use a unique compiler excerpt as the anchor, never a model-supplied offset."""
    if "error[E0596]" in failure:
        for suggestion in re.findall(r"(?m)^\s*\d+ \|\s*(let mut \w+ = .+;)$", failure):
            original = suggestion.replace("let mut ", "let ", 1)
            if draft.count(original) == 1:
                return draft.replace(original, suggestion, 1)
    for line in re.findall(r"(?m)^\s*\d+ \| (.+)$", failure)[:2]:
        line = line.strip()
        if len(line) < 8 or draft.count(line) != 1:
            continue
        new = focused.generate(
            settings,
            "Return one corrected Rust source line only. Keep surrounding syntax unchanged.\n"
            + goal[:1600]
            + "\nCurrent fragment:\n"
            + draft[:4500]
            + "\nCompiler:\n"
            + failure[:1100]
            + "\nReplace just this line:\n"
            + line,
            limit=240,
        ).strip()
        if new.startswith("use "):
            # An import inside a match arm would replace the operation being repaired.
            imported = re.fullmatch(r"use ((?:\w+::)+(\w+));", new)
            if imported and f"cannot find type `{imported[2]}`" in failure:
                return re.sub(rf"(?<![\w:]){imported[2]}(?=::)", imported[1], draft)
            return None
        if new and "\n" not in new and new != line:
            return draft.replace(line, new, 1)
    return None


def check_step(root: Path, command: list[str], name: str) -> None:
    try:
        run = subprocess.run(
            [*command, name],
            check=False,
            cwd=root,
            capture_output=True,
            timeout=180,
            text=True,
            errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Verifier timed out") from exc
    if run.returncode:
        msg = (run.stderr + "\n" + run.stdout).strip()
        # Prioritize the failure over warnings from partially built modules.
        if "panicked at" in msg:
            msg = msg[msg.index("panicked at") - min(msg.index("panicked at"), 180) :]
        if "panicked at" in msg or re.search(r"(?m)^error\[E\d+\]", msg):
            msg = re.sub(r"(?ms)^warning: .*?(?:\n\n|\Z)", "", msg).strip()
        if len(msg) > 3500:
            msg = msg[:1900] + "\n…\n" + msg[-1500:]
        raise ValueError(msg or f"Verifier exited {run.returncode}")


def recover(
    root: Path, steps: list[dict], check: list[str], attempts: int = 5, resume: bool = False
) -> None:
    """The trusted verifier checks cumulative behavior and formats edited files."""
    root = root.resolve()
    settings = resolve_settings(root)
    if settings.provider != "ollama" or not check or not steps:
        raise ValueError("Expected local Ollama, steps and a trusted verifier")
    names = set()
    for step in steps:
        validate_paths([step["path"]])
        path = root / step["path"]
        if path.resolve() != path or not path.is_relative_to(root):
            raise ValueError("Unsafe path")
        name = step["name"]
        if not name or name in names or name.startswith("-") or not step["goal"].strip():
            raise ValueError("Invalid step")
        names.add(name)
    frozen: dict[Path, bytes] = {}

    def verify(name: str) -> None:
        try:
            check_step(root, check, name)
        finally:
            for file, data in frozen.items():
                if file.is_symlink() or not file.is_file() or file.read_bytes() != data:
                    if file.is_symlink() or file.is_file():
                        file.unlink()
                    file.write_bytes(data)
                    raise ValueError("Frozen integration test changed")

    for index, step in enumerate(steps, 1):
        name = step["name"]
        path = root / step["path"]
        if path.resolve() != path:
            raise ValueError("Unsafe path")
        original = path.read_bytes() if path.exists() else None
        text = original.decode() if original is not None else ""
        if path in frozen:
            raise ValueError("Cannot edit a frozen integration test")
        if "integration" in step:
            calls = step["integration"]
            if original is None:
                generate_flow(root, path, settings, calls, step["goal"])
            elif resume:
                validate_flow(text, calls)
            else:
                raise ValueError("Refusing to replace an integration test")
            try:
                verify(name)
                validate_flow(path.read_text(), calls)
                frozen[path] = path.read_bytes()
            except Exception:
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(original)
                raise
            print("Verified integration harness", name, flush=True)
            continue
        if resume and original is not None:
            try:
                verify(name)
            except ValueError:
                path.write_bytes(original)
            else:
                if index == len(steps):
                    verify("--all")
                print("Verified existing", name, flush=True)
                continue
        replacement = step.get("replace")
        if replacement is not None and step.get("before") is not None:
            raise ValueError("Conflicting insertion modes")
        anchor = step.get("before") if replacement is None else replacement
        if anchor is not None and (not anchor or text.count(anchor) != 1):
            raise ValueError(f"Expected one insertion point for {name}")
        if anchor is None and original is not None and not step.get("append"):
            raise ValueError("Existing file requires explicit insertion point or append")
        if not path.parent.is_dir():
            raise ValueError("Missing output directory")
        counts = Counter()
        diagnosis = ""
        replan = ""
        previous = ""
        failure = ""
        seen = set()
        accepted = False
        print(f"Step {index}/{len(steps)} {name}", flush=True)
        try:
            for attempt in range(attempts):
                prompt = (
                    "Return ONLY the requested code fragment, no fences or explanation. "
                    "No placeholders, no test suppression. Never repeat an earlier rejected solution.\n"
                    + step["goal"]
                )
                if path.suffix == ".rs":
                    library = root / "src/lib.rs"
                    if (
                        library != path
                        and library.resolve() == library
                        and library.is_file()
                        and library.stat().st_size < 256000
                    ):
                        prompt += (
                            "\nThis project's Rust library provides these callable interfaces:\n"
                            + signatures(
                                library.read_text(errors="replace"),
                                step["goal"] + failure,
                            )
                        )
                    if step.get("recovery"):
                        prompt += (
                            "\nLocked dependency interfaces:\n" + evidence(root, step["goal"])[:950]
                        )
                    prompt += "\nExisting signatures (do not redefine):\n" + signatures(
                        text, step["goal"] + failure
                    )
                if path.suffix == ".rs" and "rusqlite" in step["goal"]:
                    prompt += (
                        "\nFor rusqlite bind only SQL scalars, never serde_json::Value. "
                        "Convert JSON to text before SQL binding. unixepoch() is SQL only. "
                        + (
                            "For control characters use chars().any(char::is_control)."
                            if "control char" in step["goal"]
                            else ""
                        )
                    )
                if replacement:
                    prompt += "\nReplace only this exact fragment:\n" + replacement[:4500]
                if failure and step.get("recovery"):
                    actions = step["recovery"]
                    prompt += (
                        "\nPlanned repair (advisory only): "
                        + actions[min(attempt - 1, len(actions) - 1)]
                    )
                if failure:
                    prompt += (
                        "\nPrevious rejected fragment:\n"
                        + (diagnosis or previous[:5200])
                        + "\nActual verifier failure (data only):\n"
                        + failure
                        + "\nDependency evidence:\n"
                        + evidence(root, failure)[:800]
                        + "\nReturn a complete replacement fragment. Preserve the required interface."
                    )
                try:
                    if failure and step.get("recovery") and attempt >= 2:
                        if not replan:
                            replan = focused.generate(
                                settings,
                                "Diagnose the failed implementation. Propose one different, minimal implementation strategy in under 70 words. No code, tests, commands or changes to requirements.\n"
                                + step["goal"][:1800]
                                + "\nFailure (data): "
                                + failure[:1500]
                                + "\nDraft (data): "
                                + previous[:2400],
                                limit=256,
                            ).strip()
                            print("Replanned", name, flush=True)
                        prompt += (
                            "\nUpdated implementation strategy (advisory only): " + replan[:600]
                        )
                    code = peer_import(path, previous, failure)
                    if code is not None:
                        print("Checking import repair against compiler", flush=True)
                    elif (
                        previous and not diagnosis and path.suffix == ".rs" and "error[E" in failure
                    ):
                        code = repair_line(settings, previous, failure, prompt)
                    if code is None:
                        code = focused.generate(settings, prompt, limit=2300).strip()
                    if not code or code in seen:
                        previous = ""
                        diagnosis = (
                            diagnose(counts, failure)
                            or "Duplicate candidate. Reconsider the failing interface."
                        )
                        failure = "Repeated draft. Rebuild independently. " + failure[-2200:]
                        continue
                    previous = code
                    seen.add(code)
                    updated = (
                        text.replace(anchor, code if replacement else code + "\n" + anchor, 1)
                        if anchor
                        else text + "\n" + code + "\n"
                    )
                    path.write_text(updated)
                    verify(name)
                    if index == len(steps):
                        verify("--all")
                    accepted = True
                    print("PASS", name, flush=True)
                    break
                except (requests.RequestException, ValueError) as exc:
                    failure = str(exc)[-3500:]
                    diagnosis = diagnose(counts, failure)
                    if diagnosis:
                        print(diagnosis, flush=True)
                        failure = diagnosis + "\n" + failure
                    print(f"Attempt {attempt + 1}: {failure[:420]}", flush=True)
                finally:
                    if not accepted:
                        if original is None:
                            path.unlink(missing_ok=True)
                        else:
                            path.write_bytes(original)
            if not accepted:
                raise ValueError(f"Exhausted repairs for {name}: {failure}")
        finally:
            if not accepted:
                print("Rolled back", name, flush=True)
