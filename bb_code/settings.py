from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .model_router import DEFAULT_MODEL, DEFAULT_OLLAMA_URL
from .utils import BB_DIR, ensure_bb_dirs


SETTINGS_FILE = "settings.json"


@dataclass(frozen=True)
class AgentSettings:
    provider: str = "ollama"
    opencode_url: str = ""
    ollama_url: str = DEFAULT_OLLAMA_URL
    api_base_url: str = ""
    api_key_env_var: str = "OPENAI_API_KEY"
    model: str = DEFAULT_MODEL
    timeout_seconds: int = 120
    buildly_mcp_url: str = ""
    buildly_mcp_local_command: str = ""
    agent_mode: str = "single"
    split_model_overrides: dict[str, str] | None = None
    split_api_key_env_vars: dict[str, str] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "agent_mode", str(self.agent_mode or "single").strip().lower())
        object.__setattr__(
            self,
            "split_model_overrides",
            dict(self.split_model_overrides or {}),
        )
        object.__setattr__(
            self,
            "split_api_key_env_vars",
            dict(self.split_api_key_env_vars or {}),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentSettings":
        timeout = _coerce_positive_int(data.get("timeout_seconds", 120), default=120)
        return cls(
            provider=str(data.get("provider", "ollama")),
            opencode_url=str(data.get("opencode_url", "")),
            ollama_url=str(data.get("ollama_url", DEFAULT_OLLAMA_URL)),
            api_base_url=str(data.get("api_base_url", "")),
            api_key_env_var=str(data.get("api_key_env_var", "OPENAI_API_KEY")),
            model=str(data.get("model", DEFAULT_MODEL)),
            timeout_seconds=timeout,
            buildly_mcp_url=str(data.get("buildly_mcp_url", "")),
            buildly_mcp_local_command=str(data.get("buildly_mcp_local_command", "")),
            agent_mode=str(data.get("agent_mode", "single")).strip().lower(),
            split_model_overrides=data.get("split_model_overrides") if isinstance(data.get("split_model_overrides"), dict) else None,
            split_api_key_env_vars=data.get("split_api_key_env_vars") if isinstance(data.get("split_api_key_env_vars"), dict) else None,
        )

    def with_overrides(
        self,
        *,
        provider: str | None = None,
        opencode_url: str | None = None,
        ollama_url: str | None = None,
        api_base_url: str | None = None,
        api_key_env_var: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        buildly_mcp_url: str | None = None,
        buildly_mcp_local_command: str | None = None,
        agent_mode: str | None = None,
        split_model_overrides: dict[str, str] | None = None,
        split_api_key_env_vars: dict[str, str] | None = None,
    ) -> "AgentSettings":
        return AgentSettings(
            provider=provider or self.provider,
            opencode_url=opencode_url if opencode_url is not None else self.opencode_url,
            ollama_url=ollama_url or self.ollama_url,
            api_base_url=api_base_url if api_base_url is not None else self.api_base_url,
            api_key_env_var=api_key_env_var or self.api_key_env_var,
            model=model or self.model,
            timeout_seconds=timeout_seconds or self.timeout_seconds,
            buildly_mcp_url=buildly_mcp_url if buildly_mcp_url is not None else self.buildly_mcp_url,
            buildly_mcp_local_command=buildly_mcp_local_command if buildly_mcp_local_command is not None else self.buildly_mcp_local_command,
            agent_mode=agent_mode or self.agent_mode,
            split_model_overrides=split_model_overrides if split_model_overrides is not None else self.split_model_overrides,
            split_api_key_env_vars=split_api_key_env_vars if split_api_key_env_vars is not None else self.split_api_key_env_vars,
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True) + "\n"


def settings_path(repo_root: Path) -> Path:
    return repo_root / BB_DIR / SETTINGS_FILE


def load_settings(repo_root: Path) -> AgentSettings:
    path = settings_path(repo_root)
    if not path.exists():
        return AgentSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return AgentSettings()
    if not isinstance(data, dict):
        return AgentSettings()
    try:
        return AgentSettings.from_dict(data)
    except (TypeError, ValueError):
        return AgentSettings()


def load_settings_dict(repo_root: Path) -> dict[str, Any]:
    path = settings_path(repo_root)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(repo_root: Path, settings: AgentSettings) -> Path:
    ensure_bb_dirs(repo_root)
    path = settings_path(repo_root)
    current = load_settings_dict(repo_root)
    current.update(asdict(settings))
    path.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def resolve_settings(
    repo_root: Path,
    *,
    provider: str | None = None,
    ollama_url: str | None = None,
    model: str | None = None,
    timeout_seconds: int | None = None,
) -> AgentSettings:
    settings = load_settings(repo_root)
    return settings.with_overrides(
        provider=provider or os.getenv("BB_CODE_PROVIDER"),
        ollama_url=ollama_url or os.getenv("BB_CODE_OLLAMA_URL"),
        api_base_url=os.getenv("BB_CODE_API_BASE_URL"),
        api_key_env_var=os.getenv("BB_CODE_API_KEY_ENV_VAR"),
        model=model or os.getenv("BB_CODE_MODEL"),
        timeout_seconds=timeout_seconds or _env_int("BB_CODE_TIMEOUT_SECONDS"),
    )


def _env_int(name: str) -> int | None:
    raw = os.getenv(name)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _coerce_positive_int(value: Any, *, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default
