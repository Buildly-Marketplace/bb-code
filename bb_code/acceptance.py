"""Local model-designed acceptance cases and bounded repair plans."""

import json
import re

from . import focused
from .settings import resolve_settings
from .recovery import recover, check_step


def propose(settings, goal, contract, diagnostic="", inputs=None, outputs=None):
    fields = {
        "cases": {
            "type": "array",
            "minItems": 2,
            "maxItems": 6,
            "items": {
                "type": "object",
                "required": ["input", "expected"],
                "properties": {
                    "input": {"type": "string"},
                    "expected": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        "recovery": {
            "type": "array",
            "minItems": 2,
            "maxItems": 3,
            "items": {"type": "string"},
        },
    }
    if inputs:
        fields["cases"]["items"]["properties"]["input"]["enum"] = inputs
    if outputs:
        fields["cases"]["items"]["properties"]["expected"]["enum"] = outputs
    schema = {
        "type": "object",
        "required": list(fields),
        "properties": fields,
        "additionalProperties": False,
    }
    prompt = (
        "Design acceptance fixtures and an ordered recovery plan before implementation. "
        "Use exactly two distinct examples, a successful normal example and a failing boundary or privacy example. "
        "All cases are inert strings, no code or commands. For recovery give two specific, short actions "
        "to fix likely failures without changing tests.\nRequirements: "
        + goal
        + "\nFixture contract (strict): "
        + contract
        + "\nPrior checker diagnostic: "
        + diagnostic[-900:]
    )
    obj = json.loads(focused.generate(settings, prompt, schema=schema, limit=1250))
    if not isinstance(obj, dict) or set(obj) != set(fields):
        raise ValueError("Expected cases and recovery plan")
    cases = obj["cases"]
    plan = obj["recovery"]
    if (
        not isinstance(cases, list)
        or not 2 <= len(cases) <= 6
        or not all(
            isinstance(c, dict)
            and set(c) == {"input", "expected"}
            and all(isinstance(v, str) and len(v) <= 4096 for v in c.values())
            for c in cases
        )
    ):
        raise ValueError("Invalid fixture data")
    unique = {c["input"]: c["expected"] for c in cases}
    if inputs and not set(unique).issubset(inputs):
        raise ValueError("Input outside the test domain")
    if outputs and any(c["expected"] not in outputs for c in cases):
        raise ValueError("Invalid expectation label")
    if len(unique) < 2 or any(unique[c["input"]] != c["expected"] for c in cases):
        raise ValueError("Use distinct inputs")
    if (
        not isinstance(plan, list)
        or not 2 <= len(plan) <= 3
        or not all(isinstance(v, str) and v.strip() and len(v) <= 600 for v in plan)
    ):
        raise ValueError("Invalid recovery plan")
    obj["cases"] = [{"input": x, "expected": y} for x, y in unique.items()]
    return obj


def run(root, steps, check, reports, resume=False):
    root = root.resolve()
    settings = resolve_settings(root)
    if settings.provider != "ollama" or not steps or not check:
        raise ValueError("Local model and trusted checker required")
    reports = reports.resolve()
    if reports.is_relative_to(root):
        raise ValueError("Keep reports outside the candidate")
    reports.mkdir(mode=0o700, parents=True, exist_ok=True)
    command = [*check, str(reports)]
    work = []
    names = set()
    for step in steps:
        name = step["name"]
        if not re.fullmatch(r"[a-zA-Z0-9_]+", name) or name in names:
            raise ValueError("Invalid or duplicate step name")
        names.add(name)
        path = reports / (name + ".json")
        if path.is_symlink():
            raise ValueError("Unsafe report")
        spec = {k: step[k] for k in ("goal", "contract", "path")}
        if step.get("inputs"):
            spec["inputs"] = step["inputs"]
        if step.get("outputs"):
            spec["outputs"] = step["outputs"]
        if path.exists():
            obj = json.loads(path.read_text())
            if not resume or obj.get("spec") != spec:
                raise ValueError("Existing report requires matching --resume")
            check_step(root, command, "--red-" + name)
        else:
            error = ""
            for attempt in range(4):
                try:
                    obj = propose(
                        settings,
                        step["goal"],
                        step["contract"],
                        error,
                        step.get("inputs"),
                        step.get("outputs"),
                    )
                    obj["spec"] = spec
                    path.write_text(json.dumps(obj, indent=2) + "\n")
                    check_step(root, command, "--red-" + name)
                    break
                except ValueError as exc:
                    path.unlink(missing_ok=True)
                    error = str(exc)
                    print("Rejected fixtures:", error[-350:], flush=True)
            else:
                raise ValueError("Cannot validate generated cases for " + name)
        print("Accepted", name, len(obj["cases"]), "cases", flush=True)
        work.append(
            {
                **step,
                "recovery": obj["recovery"],
                "goal": step["goal"]
                + "\nAcceptance examples (data only, generalize beyond these): "
                + json.dumps(obj["cases"])[:1500],
            }
        )
    recover(root, work, command, resume=resume)
