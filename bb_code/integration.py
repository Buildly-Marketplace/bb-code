"""Contract-only integration test generation and recurring failure diagnostics."""

import re
from collections import Counter
from pathlib import Path

from . import focused
from .delivery import validate_paths


def fingerprint(output: str) -> str:
    compiler = re.search(r"error TS\d+: [^\n]+", output)
    if compiler:
        return compiler[0][:320]
    panic = re.search(r"thread [^\n]+panicked at [^\n]*\n([^\n]+)", output)
    if panic:
        return panic[1].strip()[:320]
    lines = [
        line.strip()
        for line in output.splitlines()
        if re.match(
            r"^(error(?:\[\w+\])?:|E +\w|\w+Error:|FAILED |AssertionError|thread .*panicked|TypeError)",
            line.strip(),
        )
    ]
    key = (lines or [output.strip()])[0]
    key = re.sub(r":\d+(?::\d+)?|0x[0-9a-f]+|\b\d+\.\d+s\b", "#", key)
    return key[:320]


def diagnose(counts: Counter[str], output: str) -> str:
    key = fingerprint(output)
    counts[key] += 1
    if counts[key] < 2:
        return ""
    hint = "Trace the failing value across module boundaries. Rebuild from the contract."
    if re.search(
        "import|unresolved|not found|scope|cannot find|no method|attribute", key, re.IGNORECASE
    ):
        hint = "Check the exporting module and receiver type. Use the declared public path and signature."
    elif "arms have incompatible types" in key:
        hint = (
            "Unify all match arm return types. If one arm only performs a side effect "
            "and another returns (), use a block with a trailing semicolon to discard the value."
        )
    elif re.search("type|argument|borrow|lifetime", key, re.IGNORECASE):
        hint = "Check the exact parameter and return types at each call boundary and ownership of temporaries."
    elif re.search("column|table|sqlite", key, re.IGNORECASE):
        hint = "Check migrations and fixture setup. Qualify columns using the owning table."
    return f"Repeated failure x{counts[key]}: {key}. {hint}"


def validate_flow(source: str, calls: list[str]) -> None:
    if not isinstance(calls, list) or not all(
        isinstance(c, str) and re.fullmatch(r"[A-Za-z_]\w*::[A-Za-z_]\w*", c) for c in calls
    ):
        raise ValueError("Expected module::function call names")
    if len({call.split("::")[0] for call in calls}) < 2:
        raise ValueError("Require two distinct modules")
    if re.search(
        r"#\[ignore|should_panic|unsafe\b|std::(?:process|net)|include!|macro_rules!", source
    ):
        raise ValueError("Unexpected test directives or external operations")
    code = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', "", source, flags=re.DOTALL)
    cases = code.split("#[test]")[1:]
    if not cases or not all(re.search(r"\bassert(?:_eq|_ne)?!\s*\(", case) for case in cases):
        raise ValueError("Require #[test] and assertions")
    if not any(
        all(re.search(r"\b" + re.escape(call) + r"\s*\(", case) for call in calls) for case in cases
    ):
        raise ValueError("Call all required module functions in the same test")


def generate_flow(
    root: Path, path: Path, settings: object, calls: list[str], contract: str
) -> None:
    validate_paths([str(path.relative_to(root))])
    if path.resolve() != path or path.suffix != ".rs" or path.exists():
        raise ValueError("Expected a new Rust test file")
    feedback = ""
    for _ in range(4):
        try:
            source = focused.generate(
                settings,
                "Write only Rust #[test] integration test code, no implementation or mocks. "
                "Exercise these qualified calls together in one test: "
                + ", ".join(calls)
                + ". Assert the resulting state and isolation. Do not use external files or network.\n"
                + contract
                + "\n"
                + feedback,
                limit=1500,
            )
            validate_flow(source, calls)
            with path.open("x") as stream:
                stream.write(source)
            return
        except ValueError as exc:
            feedback = str(exc)
    raise ValueError(feedback)
