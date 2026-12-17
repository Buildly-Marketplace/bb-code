from __future__ import annotations

import re

from dataclasses import dataclass
import os
from typing import Any

import requests

from .model_pool import MODEL_POOL
from .gpu import lease
from .providers import PROVIDERS, credential
from . import usage

DEFAULT_OLLAMA_URL = "http://alderaan.home:11434"
DEFAULT_NUM_CTX = 16384
DEFAULT_MODEL = "qwen2.5-coder:14b"


class ModelError(RuntimeError):
    """Base class for local model errors."""


class OllamaNotRunningError(ModelError):
    """Raised when the Ollama server cannot be reached."""


class ModelNotFoundError(ModelError):
    """Raised when the requested local model is unavailable."""


class ModelTimeoutError(ModelError):
    """Raised when the local model request times out."""


@dataclass(frozen=True)
class OllamaClient:
    base_url: str = DEFAULT_OLLAMA_URL
    model: str = DEFAULT_MODEL
    timeout_seconds: int = 120
    think: bool = False
    num_ctx: int = 0  # 0 = the model's own setting if it has one, else DEFAULT_NUM_CTX

    def generate(self, prompt: str, json_mode: bool = False) -> str:
        with lease(self.base_url, self.model):
            return self._generate(prompt, json_mode)

    def _generate(self, prompt, json_mode):
        self.ensure_model_available()
        options: dict[str, Any] = {"temperature": 0.2}
        ctx = self.num_ctx or (None if self._model_num_ctx() else DEFAULT_NUM_CTX)
        if ctx:
            options["num_ctx"] = ctx
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            # Thinking models otherwise reason first — many times slower, and with a short
            # budget they can return an empty answer. Harmless for non-thinking models.
            "think": self.think,
            "options": options,
        }
        if json_mode:
            payload["format"] = "json"  # constrain output to valid JSON (agent edits)
        try:
            response = requests.post(
                f"{self.base_url.rstrip('/')}/api/generate",
                json=payload,
                timeout=self.timeout_seconds,
            )
            if (
                self.think
                and response.status_code == 400
                and "does not support thinking" in response.text.lower()
            ):
                response = requests.post(
                    f"{self.base_url.rstrip('/')}/api/generate",
                    json={**payload, "think": False},
                    timeout=self.timeout_seconds,
                )
        except requests.Timeout as exc:
            raise ModelTimeoutError(
                f"Ollama did not finish generation within {self.timeout_seconds} seconds."
            ) from exc
        except requests.RequestException as exc:
            raise OllamaNotRunningError(
                f"Could not connect to Ollama at {self.base_url}."
            ) from exc

        if response.status_code == 404:
            raise ModelNotFoundError(
                f"Model `{self.model}` was not found by Ollama."
            )
        if response.status_code >= 400:
            raise ModelError(
                f"Ollama returned HTTP {response.status_code}: {response.text[:300]}"
            )

        data = response.json()
        usage.record("ollama", self.model, data)
        output = str(data.get("response", "")).strip()
        if not output:
            raise ModelError("Ollama returned an empty response.")
        return output

    def ensure_model_available(self) -> None:
        available = set(self.list_models())
        if self.model not in available and f"{self.model}:latest" in available:
            object.__setattr__(self, "model", f"{self.model}:latest")  # `gemma3` = `gemma3:latest`
        if self.model not in available:
            raise ModelNotFoundError(
                f"Model `{self.model}` is not installed in Ollama."
            )

    def _model_num_ctx(self) -> int:
        """num_ctx from the model's Modelfile (0 if unset or unknown); cached per client."""
        cached = getattr(self, "_num_ctx_cache", None)
        if cached is not None:
            return cached
        value = 0
        try:
            response = requests.post(f"{self.base_url.rstrip('/')}/api/show",
                                     json={"model": self.model}, timeout=10)
            if response.status_code < 400:
                match = re.search(r"(?m)^num_ctx\s+(\d+)", response.json().get("parameters", ""))
                value = int(match.group(1)) if match else 0
        except (requests.RequestException, ValueError):
            value = 0
        object.__setattr__(self, "_num_ctx_cache", value)
        return value

    def list_models(self) -> list[str]:
        try:
            response = requests.get(
                f"{self.base_url.rstrip('/')}/api/tags",
                timeout=5,
            )
        except requests.Timeout as exc:
            raise ModelTimeoutError("Ollama did not respond to the model list request.") from exc
        except requests.RequestException as exc:
            raise OllamaNotRunningError(
                f"Could not connect to Ollama at {self.base_url}."
            ) from exc

        if response.status_code >= 400:
            raise ModelError(
                f"Ollama returned HTTP {response.status_code}: {response.text[:300]}"
            )

        models = response.json().get("models", [])
        return sorted(str(model.get("name", "")) for model in models if model.get("name"))


@dataclass(frozen=True)
class SpecialistClient:
    base_url: str = DEFAULT_OLLAMA_URL
    role: str = "code"
    timeout_seconds: int = 120

    def __post_init__(self) -> None:
        if self.role not in MODEL_POOL:
            raise ModelError(f"Unknown specialist role: `{self.role}`")

    def generate(self, prompt: str) -> str:
        profile = MODEL_POOL[self.role]
        client = OllamaClient(
            base_url=self.base_url,
            model=profile["model"],
            timeout_seconds=self.timeout_seconds,
        )
        return client.generate(prompt)


@dataclass(frozen=True)
class OpenAICompatibleClient:
    base_url: str
    model: str
    provider_name: str = "openai-compatible"
    api_key_env_var: str = "OPENAI_API_KEY"
    timeout_seconds: int = 120

    def generate(self, prompt: str) -> str:
        api_key = credential(self.provider_name, self.api_key_env_var)
        if not api_key:
            raise ModelError(f"Add a {self.provider_name} API key in Providers or set `{self.api_key_env_var}`.")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
        }
        try:
            response = requests.post(
                f"{self.base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as exc:
            raise ModelTimeoutError(
                f"Remote model did not finish generation within {self.timeout_seconds} seconds."
            ) from exc
        except requests.RequestException as exc:
            raise ModelError(f"Could not connect to remote API at {self.base_url}.") from exc

        if response.status_code >= 400:
            raise ModelError(f"Remote API returned HTTP {response.status_code}: {response.text[:300]}")

        data = response.json()
        usage.record(self.provider_name, self.model, data.get("usage"))
        choices = data.get("choices", [])
        if not choices:
            raise ModelError("Remote API returned no choices.")
        message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        output = str(message.get("content", "")).strip()
        if not output:
            raise ModelError("Remote API returned an empty response.")
        return output

    def list_models(self) -> list[str]:
        api_key = credential(self.provider_name, self.api_key_env_var)
        if not api_key:
            raise ModelError(f"Add a {self.provider_name} API key in Providers or set `{self.api_key_env_var}`.")
        try:
            response = requests.get(
                f"{self.base_url.rstrip('/')}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10,
            )
        except requests.Timeout as exc:
            raise ModelTimeoutError("Remote API did not respond to the model list request.") from exc
        except requests.RequestException as exc:
            raise ModelError(f"Could not connect to remote API at {self.base_url}.") from exc

        if response.status_code >= 400:
            raise ModelError(
                f"Remote API returned HTTP {response.status_code}: {response.text[:300]}"
            )

        data = response.json().get("data", [])
        models: list[str] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    models.append(str(item["id"]))
        return sorted(models)


@dataclass(frozen=True)
class AnthropicClient:
    model: str = "claude-sonnet-5"
    api_key_env_var: str = "ANTHROPIC_API_KEY"
    timeout_seconds: int = 120
    base_url: str = "https://api.anthropic.com/v1"

    def _headers(self) -> dict:
        key = credential('anthropic') if self.api_key_env_var == 'ANTHROPIC_API_KEY' else os.getenv(self.api_key_env_var)
        if not key:
            raise ModelError(f'Add a Claude API key in Providers or set {self.api_key_env_var}.')
        return {'x-api-key':key,'anthropic-version':'2023-06-01','content-type':'application/json'}

    def generate(self, prompt: str) -> str:
        try:
            response = requests.post(self.base_url.rstrip('/') + '/messages', headers=self._headers(),
                json={'model':self.model,'max_tokens':4096,'messages':[{'role':'user','content':prompt}]},
                timeout=self.timeout_seconds)
        except requests.RequestException as exc:
            raise ModelError('Could not connect to Claude. Check the connection and try again.') from exc
        if response.status_code >= 400:
            raise ModelError(f'Claude returned HTTP {response.status_code}. Check the API key and selected model.')
        data = response.json()
        usage.record('anthropic', self.model, data.get('usage'))
        text = '\n'.join(block.get('text','') for block in data.get('content',[]) if block.get('type') == 'text').strip()
        if not text:
            raise ModelError('Claude returned no text response.')
        return text

    def list_models(self) -> list[str]:
        models = []
        after = None
        try:
            for _ in range(10):
                params = {'limit':100}
                if after: params['after_id'] = after
                response = requests.get(self.base_url.rstrip('/') + '/models',headers=self._headers(),params=params,timeout=10)
                if response.status_code >= 400:
                    raise ModelError(f'Claude model discovery returned HTTP {response.status_code}.')
                data = response.json()
                models.extend(str(model['id']) for model in data.get('data',[]) if model.get('id'))
                if not data.get('has_more'): break
                after = data.get('last_id')
                if not after: break
        except requests.RequestException as exc:
            raise ModelError('Could not retrieve Claude models.') from exc
        return sorted(set(models))


@dataclass(frozen=True)
class ProviderConfig:
    provider: str
    base_url: str
    model: str
    api_key_env_var: str
    timeout_seconds: int = 120
    think: bool = False
    num_ctx: int = 0


PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    "ollama": {"base_url": DEFAULT_OLLAMA_URL, "model": DEFAULT_MODEL, "api_key_env_var": ""},
    "openai-compatible": {"base_url": "", "model": DEFAULT_MODEL, "api_key_env_var": "OPENAI_API_KEY"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4.1", "api_key_env_var": "OPENAI_API_KEY"},
    "anthropic": {
        "base_url": "https://api.anthropic.com",
        "model": "claude-sonnet-5",
        "api_key_env_var": "ANTHROPIC_API_KEY",
    },
}

SUPPORTED_PROVIDERS: tuple[str, ...] = tuple(PROVIDER_DEFAULTS)


def create_client(config: ProviderConfig) -> "OllamaClient | OpenAICompatibleClient | AnthropicClient":
    if config.provider == "ollama":
        return OllamaClient(
            base_url=config.base_url or DEFAULT_OLLAMA_URL,
            model=config.model or DEFAULT_MODEL,
            **({"think": True} if config.think else {}),
            **({"num_ctx": config.num_ctx} if config.num_ctx else {}),
            timeout_seconds=config.timeout_seconds,
        )
    if config.provider in {"openai", "anthropic"}:
        if config.base_url and config.base_url.rstrip("/") not in {PROVIDERS[config.provider]["base_url"], PROVIDER_DEFAULTS[config.provider]["base_url"]}:
            raise ModelError("Use the official provider endpoint or configure a separate compatible provider.")
    if config.provider == "anthropic":
        return AnthropicClient(
            base_url=(config.base_url or PROVIDER_DEFAULTS["anthropic"]["base_url"]).rstrip("/").removesuffix("/v1") + "/v1",
            model=config.model or PROVIDER_DEFAULTS["anthropic"]["model"],
            api_key_env_var=config.api_key_env_var if config.api_key_env_var not in {"", "OPENAI_API_KEY"} else "ANTHROPIC_API_KEY",
            timeout_seconds=config.timeout_seconds,
        )
    if config.provider in ("openai", "openai-compatible"):
        if not config.base_url:
            raise ModelError(f"Remote API base URL is required for provider `{config.provider}`.")
        return OpenAICompatibleClient(
            base_url=config.base_url,
            model=config.model,
            provider_name=config.provider,
            api_key_env_var=config.api_key_env_var or "OPENAI_API_KEY",
            timeout_seconds=config.timeout_seconds,
        )
    raise ModelError(f"Unsupported provider `{config.provider}`.")


def generate_json(client: Any, prompt: str) -> str:
    """Ask for JSON-constrained output when the client supports it (Ollama ``format``)."""
    if isinstance(client, OllamaClient):
        return client.generate(prompt, json_mode=True)
    return client.generate(prompt)
