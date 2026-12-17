"""Classify observed tool outcomes without treating model prose as verification."""
from __future__ import annotations

import json
from typing import Any


def classify_tools(tools: list[dict[str, Any]], *, inspection: bool = False) -> dict[str, Any]:
    pending: dict[tuple[str, str | None], dict[str, Any]] = {}
    warnings = []
    historical = 0
    recovered = 0
    attempts: dict[tuple[str, str | None], int] = {}
    commands: dict[str, dict[str, Any]] = {}
    for tool in tools:
        name = str(tool.get("tool", "unknown"))
        state = tool.get("state", {})
        args = state.get("input", {})
        args = args if isinstance(args, dict) else {}
        metadata = state.get("metadata", {})
        metadata = metadata if isinstance(metadata, dict) else {}
        if name == "invalid":
            name = str(args.get("tool", "invalid"))
            key = (name, None)  # A malformed call has no trustworthy operation arguments.
        elif name == "bash":
            key = (name, json.dumps([args.get("command", "").strip(), args.get("workdir", args.get("cwd", ""))]))
        else:
            target = args.get("filePath", args.get("path"))
            key = (name, str(target) if target is not None else None)
        failed = (tool.get("tool") == "invalid" or state.get("status") != "completed"
                  or (name == "bash" and metadata.get("exit") != 0))
        if name == "bash":
            commands[key[1]] = {"command": args.get("command", ""), "exit": metadata.get("exit"),
                                "working_directory": args.get("workdir", args.get("cwd", ""))}
        inspection_miss = name == "read" and str(state.get("error", "")).startswith("Error: File not found:")
        unavailable = str(state.get("error", "")).startswith("Model tried to call unavailable tool")
        if inspection and failed and state.get("status") == "error" and (inspection_miss or unavailable):
            warnings.append({"tool": name, "input": args, "error": state.get("error")})
            historical += 1
            continue
        if failed:
            historical += 1
            attempts[key] = attempts.get(key, 0) + 1
            pending[key] = {"tool": name, "input": args, "error": state.get("error"), "exit": metadata.get("exit")}
        else:
            pending.pop(key, None)
            recovered += attempts.pop(key, 0)
            recovered += attempts.pop((name, None), 0)
            pending.pop((name, None), None)  # A valid call recovers a malformed call to that tool.
    unresolved = list(pending.values())
    return {
        "status": "needs_review" if unresolved else "completed",
        "historical_tool_errors": historical,
        "inspection_warnings": warnings,
        "tool_errors": len(unresolved),
        "recovered_tool_errors": recovered,
        "unresolved_errors": unresolved,
        "command_results": list(commands.values()),
        "verification": ("Unresolved tool/command failures need review." if unresolved else
                         "Recorded operations completed; review the diff and test coverage. Task correctness is not automatically certified."),
    }


def unexecuted_calls(text: str) -> bool:
    """Detect a tool request printed as the entire answer. Never execute its contents."""
    value = text.strip()
    if value.startswith(("```json\n", "```\n")) and value.endswith("```"):
        value = value.split("\n", 1)[1][:-3].strip()
    if not value.startswith(("[", "{")):
        return False
    try:
        parsed = json.loads(value)
    except (ValueError, RecursionError):
        return False
    calls = parsed if isinstance(parsed, list) else [parsed]
    return bool(calls) and all(
        isinstance(call, dict)
        and call.get("name") in ("bash", "read", "edit", "write", "glob", "grep", "apply_patch")
        and isinstance(call.get("arguments"), dict)
        for call in calls
    )


def rust_check_needed(tools):
    """Require a successful Cargo test after the latest Rust edit."""
    import re

    pending = False
    for tool in tools:
        state = tool.get("state") or {}
        args = state.get("input") or {}
        if state.get("status") != "completed" or not isinstance(args, dict):
            continue
        if tool.get("tool") in {"edit", "write", "multiedit", "apply_patch"}:
            if re.search(r'(?:\.rs|Cargo\.(?:toml|lock))$', str(
                args.get("filePath") or args.get("path") or args.get("patchText") or ""
            ), re.MULTILINE):
                pending = True
        elif tool.get("tool") == "bash" and re.fullmatch(
            r'(?:/[\w./-]+/)?cargo test(?: (?:--locked|--offline|--workspace|--all-targets|--all-features|--frozen))*',
            str(args.get("command", "")).strip()
        ):
            if (state.get("metadata") or {}).get("exit") == 0:
                pending = False
    return pending
