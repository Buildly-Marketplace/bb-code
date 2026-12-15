from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from .model_router import DEFAULT_MODEL, DEFAULT_OLLAMA_URL, PROVIDER_DEFAULTS, ProviderConfig
from .utils import BB_DIR, ensure_bb_dirs


SETTINGS_FILE = "settings.json"

# Work types a mode/command can be assigned its own provider for, at the user's
# discretion. Anything not present here falls back to the top-level `provider`.
WORK_MODES: tuple[str, ...] = ("agent", "plan", "debug", "hints")
THINKING_TIMEOUT_SECONDS = 900


@dataclass(frozen=True)
class AgentSettings:
    provider: str = "ollama"
    opencode_url: str = ""
    ollama_url: str = DEFAULT_OLLAMA_URL
    api_base_url: str = ""
    api_key_env_var: str = "OPENAI_API_KEY"
    model: str = DEFAULT_MODEL
    timeout_seconds: int = 120
    # Ollama: let thinking models (qwen3/3.5, gemma4, deepseek-r1) reason before answering.
    # Off by default — it is many times slower and agent edits don't need it.
    think: bool = False
    # Work modes that always think, even when `think` is off: planning benefits from
    # reasoning and isn't latency-sensitive; Agent/Debug/Hints edits stay fast.
    think_modes: list[str] = field(default_factory=lambda: ["plan"])
    # Ollama context window. 0 = automatic: the model's own num_ctx if its Modelfile sets
    # one (e.g. *-64k models), otherwise 16384.
    num_ctx: int = 0
    # Optional per-provider overrides (base_url/model/api_key_env_var), keyed by
    # provider name. Only needed for a provider that isn't the default one above,
    # e.g. {"anthropic": {"model": "claude-opus-5"}}.
    providers: dict[str, dict[str, str]] = field(default_factory=dict)
    # Optional per-mode provider selection, e.g. {"agent": "anthropic", "plan": "ollama"}.
    # A mode with no entry here uses the default `provider`.
    mode_providers: dict[str, str] = field(default_factory=dict)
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
            think=data.get("think") is True,
            think_modes=_parse_think_modes(data.get("think_modes", ["plan"])),
            num_ctx=_coerce_positive_int(data.get("num_ctx"),default=0),
            buildly_mcp_url=str(data.get("buildly_mcp_url", "")),
            buildly_mcp_local_command=str(data.get("buildly_mcp_local_command", "")),
            agent_mode=str(data.get("agent_mode", "single")).strip().lower(),
            split_model_overrides=data.get("split_model_overrides") if isinstance(data.get("split_model_overrides"), dict) else None,
            split_api_key_env_vars=data.get("split_api_key_env_vars") if isinstance(data.get("split_api_key_env_vars"), dict) else None,
            providers=_parse_providers(data.get("providers")),
            mode_providers=_parse_mode_providers(data.get("mode_providers")),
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
        think: bool | None = None,
        num_ctx: int | None = None,
        buildly_mcp_url: str | None = None,
        buildly_mcp_local_command: str | None = None,
        agent_mode: str | None = None,
        split_model_overrides: dict[str, str] | None = None,
        split_api_key_env_vars: dict[str, str] | None = None,
        providers: dict[str, dict[str, str]] | None = None,
        mode_providers: dict[str, str] | None = None,
    ) -> "AgentSettings":
        return AgentSettings(
            provider=provider or self.provider,
            opencode_url=opencode_url if opencode_url is not None else self.opencode_url,
            ollama_url=ollama_url or self.ollama_url,
            api_base_url=api_base_url if api_base_url is not None else self.api_base_url,
            api_key_env_var=api_key_env_var or self.api_key_env_var,
            model=model or self.model,
            timeout_seconds=timeout_seconds or self.timeout_seconds,
            think=think if think is not None else self.think,
            think_modes=list(self.think_modes),
            num_ctx=num_ctx if num_ctx is not None else self.num_ctx,
            buildly_mcp_url=buildly_mcp_url if buildly_mcp_url is not None else self.buildly_mcp_url,
            buildly_mcp_local_command=buildly_mcp_local_command if buildly_mcp_local_command is not None else self.buildly_mcp_local_command,
            agent_mode=agent_mode or self.agent_mode,
            split_model_overrides=split_model_overrides if split_model_overrides is not None else self.split_model_overrides,
            split_api_key_env_vars=split_api_key_env_vars if split_api_key_env_vars is not None else self.split_api_key_env_vars,
            providers=providers if providers is not None else self.providers,
            mode_providers=mode_providers if mode_providers is not None else self.mode_providers,
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True) + "\n"

    def provider_for_mode(self, mode: str) -> str:
        """Which provider handles a given work mode, honoring per-mode overrides."""
        return self.mode_providers.get(mode) or self.provider

    def provider_config(self, provider: str | None = None) -> ProviderConfig:
        """Effective connection config for `provider` (defaults to the primary provider)."""
        target = provider or self.provider
        defaults = PROVIDER_DEFAULTS.get(target, {})
        if target == self.provider:
            base_url = (self.ollama_url if target == "ollama" else self.api_base_url) or defaults.get("base_url", "")
            model = self.model or defaults.get("model", "")
            api_key_env_var = self.api_key_env_var or defaults.get("api_key_env_var", "")
        else:
            base_url = defaults.get("base_url", "")
            model = defaults.get("model", "")
            api_key_env_var = defaults.get("api_key_env_var", "")
        overrides = self.providers.get(target, {})
        base_url = overrides.get("base_url") or base_url
        model = overrides.get("model") or model
        api_key_env_var = overrides.get("api_key_env_var") or api_key_env_var
        return ProviderConfig(
            provider=target,
            base_url=base_url,
            model=model,
            api_key_env_var=api_key_env_var,
            timeout_seconds=self.timeout_seconds,
            think=self.think,
            num_ctx=self.num_ctx,
        )

    def thinks_in(self, mode: str) -> bool:
        return self.think or mode in self.think_modes

    def provider_config_for_mode(self, mode: str) -> ProviderConfig:
        config = self.provider_config(self.provider_for_mode(mode))
        if config.provider == "ollama" and self.thinks_in(mode):
            # Thinking takes minutes, not seconds: give it room to finish.
            config = replace(config, think=True,
                             timeout_seconds=max(config.timeout_seconds, THINKING_TIMEOUT_SECONDS))
        return config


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
        think=_env_bool("BB_CODE_THINK"),
        num_ctx=_env_int("BB_CODE_NUM_CTX"),
    )


def _parse_providers(raw: Any) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        return {}
    providers: dict[str, dict[str, str]] = {}
    for name, overrides in raw.items():
        if isinstance(overrides, dict):
            providers[str(name)] = {str(key): str(value) for key, value in overrides.items()}
    return providers


def _parse_mode_providers(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {str(mode): str(provider) for mode, provider in raw.items()}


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


def _env_bool(name: str) -> bool | None:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return None
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_think_modes(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return ["plan"]
    return [str(mode) for mode in raw if str(mode) in WORK_MODES]
