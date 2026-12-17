"""Split outlined artifacts into independently checked, immutable sections."""

import ast
import re
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import focused


def outline(brief: str, path: str) -> list[str]:
    lines = [
        line.split(":", 1)[1].strip() for line in brief.splitlines() if line.startswith(path + ":")
    ]
    return [
        part.strip()
        for line in lines
        for part in re.split(r"\s*;\s*(?=## |def )", line)
        if part.strip()
    ]


def compose(
    settings: object,
    root: Path,
    path: str,
    brief: str,
    verify: Callable[[], None],
    *,
    context: str = "",
) -> None:
    parts = contracts(brief, path)
    target = root / path
    markdown = path.endswith(".md")
    if not 2 <= len(parts) <= 24 or not (markdown or path.endswith(".py")):
        raise ValueError("Expected 2–24 Markdown sections or Python functions")
    if (
        target.resolve() != target
        or not target.is_relative_to(root)
        or target.exists()
        or target.is_symlink()
    ):
        raise ValueError("Expected a safe new output")
    rules = "\n".join(line for line in brief.splitlines() if not re.match(r"^[\w./-]+\.\w+:", line))
    headings = [part.split(" | ")[0].split(" :: ")[0] for part in parts]
    if len(set(headings)) != len(parts):
        raise ValueError("Section names must be unique")
    accepted = []
    with tempfile.TemporaryDirectory(dir=root) as folder:
        for index, part in enumerate(parts):
            name = f"part{index}{target.suffix}"
            scratch = Path(folder) / name
            goal, *terms = part.split(" | ")
            heading = headings[index]

            def check(
                file: Path = scratch, required: list[str] = terms, title: str = heading
            ) -> None:
                text = file.read_text().strip()
                if markdown:
                    if (
                        not text.startswith(title + "\n")
                        or len(re.findall(r"(?m)^#{1,2} ", text)) != 1
                    ):
                        raise ValueError(f"Use exactly one heading: {title}")
                else:
                    nodes = ast.parse(text).body
                    if (
                        len(nodes) != 1
                        or not isinstance(nodes[0], ast.FunctionDef)
                        or not text.startswith(title)
                    ):
                        raise ValueError(f"Expected only {title}")
                missing = [term for term in required if term.casefold() not in text.casefold()]
                if missing:
                    raise ValueError("Preserve these literal requirements: " + ", ".join(missing))

            print(f"{path} {index + 1}/{len(parts)} {heading}", flush=True)
            focused.artifact(
                settings,
                Path(folder),
                name,
                f"{rules}\nWrite only this section. First line exactly {heading}\n{goal}\nRequired literal terms: {terms}",
                check,
                context=context[:2500],
                limit=1050,
                retries=5,
            )
            accepted.append(scratch.read_text().strip())
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x") as stream:
            stream.write("\n\n".join(accepted) + "\n")
        try:
            if not markdown:
                compile(target.read_text(), path, "exec")
            validate(brief, path, target.read_text())
            verify()
        except BaseException:
            target.unlink(missing_ok=True)
            raise


def contracts(brief: str, path: str) -> list[str]:
    parts = outline(brief, path)
    if path.endswith(".md") and len(parts) == 1:
        goal = parts[0]
        chunks = re.split(r"\s*;\s*|(?<=\.)\s+(?=[A-Z])", goal)
        if len(chunks) >= 3 and not goal.startswith("#") and " | " not in goal:
            parts = []
            for i, chunk in enumerate(chunks):
                words = re.findall(r"[\w-]+", chunk)
                if not words:
                    continue
                heading = ("# " if i == 0 else "## ") + " ".join(words[:5])
                literals = re.findall(r"`([^`]+)`", chunk)
                parts.append(" | ".join([heading + " :: " + chunk, *literals]))
    if len(parts) < 2 or not path.endswith((".md", ".py")):
        return []
    prefix = ("# ", "## ") if path.endswith(".md") else "def "
    return parts if all(part.startswith(prefix) for part in parts) else []


def validate(brief: str, path: str, text: str) -> None:
    parts = contracts(brief, path)
    if not parts:
        return
    if path.endswith(".md"):
        blocks = re.split(r"(?m)(?=^#{1,2} )", text)
        blocks = [block.strip() for block in blocks if block.strip()]
    else:
        try:
            blocks = [ast.get_source_segment(text, node) or "" for node in ast.parse(text).body]
        except SyntaxError as error:
            raise ValueError("Invalid Python section") from error
    if len(blocks) != len(parts):
        raise ValueError("Preserve every required section")
    for block, part in zip(blocks, parts, strict=True):
        goal, *terms = part.split(" | ")
        heading = goal.split(" :: ")[0]
        if not block.startswith(heading) or any(
            term.casefold() not in block.casefold() for term in terms
        ):
            raise ValueError(f"Restore section requirement: {part}")
