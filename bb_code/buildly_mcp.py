from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


_BUILDLY_MCP_URL_STEM = "/mcp"
_BUILDLY_MCP_URL_KEYWORDS = ("/mcp", "mcp", "buster")
_BUILDLY_PROVIDERS = {"buildly", "buster"}


def is_buildly_enabled(settings: Any) -> bool:
    provider = str(getattr(settings, "provider", "") or "").strip().lower()
    if provider in _BUILDLY_PROVIDERS or provider == "buildly/buster":
        return True

    api_base_url = _strip_trailing_slash(str(getattr(settings, "api_base_url", "") or ""))
    if api_base_url and _is_buster_url(api_base_url):
        return True

    mcp_url = _first_non_empty(
        getattr(settings, "buildly_mcp_url", None),
        getattr(settings, "mcp_url", None),
    )
    if mcp_url:
        return True

    local_command = _first_non_empty(
        getattr(settings, "buildly_mcp_local_command", None),
        getattr(settings, "mcp_local_command", None),
    )
    return bool(local_command)


def buildly_mcp_status(settings: Any) -> dict[str, Any]:
    provider = str(getattr(settings, "provider", "") or "").strip().lower()
    provided_api_base_url = _strip_trailing_slash(str(getattr(settings, "api_base_url", "") or ""))
    provided_api_key_env_var = str(getattr(settings, "api_key_env_var", "") or "OPENAI_API_KEY").strip() or "OPENAI_API_KEY"
    model = str(getattr(settings, "model", "") or "").strip()
    timeout_seconds = int(getattr(settings, "timeout_seconds", 120) or 120)

    buildly_mcp_url = _first_non_empty(
        getattr(settings, "buildly_mcp_url", None),
        getattr(settings, "mcp_url", None),
    )
    if not buildly_mcp_url and provided_api_base_url:
        candidate = _first_candidate_for_mcp_url(provided_api_base_url)
        if candidate:
            buildly_mcp_url = candidate

    buildly_local_command = _first_non_empty(
        getattr(settings, "buildly_mcp_local_command", None),
        getattr(settings, "mcp_local_command", None),
    )

    has_api_key_env_var = bool(os.getenv(provided_api_key_env_var))

    seen_url_types: set[str] = set()
    seen_endpoint_urls: set[str] = set()
    seen_transports: set[str] = set()
    available_tools: list[str] = []
    status = "disabled"
    active_url = None
    active_transport = None
    error = None

    if provider in _BUILDLY_PROVIDERS or provider == "buildly/buster" or provided_api_base_url or buildly_mcp_url or buildly_local_command:
        if buildly_mcp_url:
            seen_transports.add("sse")
            seen_url_types.add("explicit-mcp-url")
            seen_endpoint_urls.add(buildly_mcp_url)
            active_url = buildly_mcp_url
            active_transport = "sse"
        elif provided_api_base_url:
            seen_url_types.add("existing-api-base-url")
            seen_endpoint_urls.add(provided_api_base_url)
            active_url = provided_api_base_url
            active_transport = "http"
        elif buildly_local_command:
            seen_transports.add("stdio")
            active_transport = "stdio"
            active_url = f"local:{buildly_local_command}"
            seen_url_types.add("local-stdio")

        if is_explicit_local_only(settings):
            status = "disabled: remote not enabled"
            error = "Buildly MCP is configured for local-only mode and is not enabled by default."
        else:
            status = "configured"
            error = "Configure and test this server in MCP Connections. Enabled tools run through approval-gated Agent sessions."

    return {
        "enabled": is_buildly_enabled(settings),
        "status": status,
        "provider": provider or None,
        "model": model or None,
        "timeoutSeconds": timeout_seconds,
        "apiKeyAvailable": has_api_key_env_var if provided_api_base_url else None,
        "buildlyMcpUrl": buildly_mcp_url,
        "buildlyLocalCommand": buildly_local_command,
        "activeUrl": active_url,
        "activeTransport": active_transport,
        "seenUrlTypes": sorted(seen_url_types),
        "seenTransportCandidates": sorted(seen_transports),
        "seenEndpointUrls": sorted(seen_endpoint_urls),
        "availableTools": available_tools,
        "error": error,
    }


def list_available_tools(settings: Any) -> dict[str, Any]:
    status = buildly_mcp_status(settings)
    tools: list[dict[str, Any]] = []
    for name in status.get("availableTools", []):
        tools.append({"name": name, "source": "buildly-mcp-status"})

    return {
        "enabled": status.get("enabled", False),
        "tools": tools,
        "toolCount": len(tools),
        "status": status.get("status", "disabled"),
        "activeTransport": status.get("activeTransport"),
        "activeUrl": status.get("activeUrl"),
        "error": status.get("error"),
    }


def call_tool(settings: Any, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    status = buildly_mcp_status(settings)
    return {
        "status": "unsupported",
        "toolName": tool_name,
        "arguments": arguments,
        "buildlyStatus": status.get("status"),
        "output": None,
        "error": "Direct tool calls are unsupported here. Enable the server in MCP Connections and use Agent mode for approval-gated execution.",
    }


def load_settings_dict(repo_root: Path) -> dict[str, Any]:
    settings_path = repo_root / ".bb" / "settings.json"
    if not settings_path.exists():
        return {}
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def detect_local_mode(settings: Any) -> bool:
    return is_explicit_local_only(settings)


def is_explicit_local_only(settings: Any) -> bool:
    return bool(_first_non_empty(
        getattr(settings, "buildly_mcp_local_command", None),
        getattr(settings, "mcp_local_command", None),
    ))


def _strip_trailing_slash(value: str) -> str:
    if value.endswith("/") and value != "/" and not value.startswith("file://"):
        return value[:-1]
    return value


def _is_buster_url(value: str) -> bool:
    lowered = value.lower()
    if lowered.startswith("local:"):
        return False
    return _BUILDLY_MCP_URL_KEYWORDS[0] in lowered or any(keyword in lowered for keyword in _BUILDLY_MCP_URL_KEYWORDS[1:])


def _first_candidate_for_mcp_url(api_base_url: str) -> str | None:
    if not api_base_url:
        return None
    candidate = f"{_strip_trailing_slash(api_base_url)}{_BUILDLY_MCP_URL_STEM}"
    if candidate != api_base_url and _is_buster_url(candidate):
        return candidate
    if _is_buster_url(api_base_url):
        return api_base_url
    return None


def _first_non_empty(*values: Any) -> str | None:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return None
