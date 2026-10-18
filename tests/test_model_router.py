from __future__ import annotations

from bb_code.model_router import (
    AnthropicClient,
    ModelError,
    OllamaClient,
    OpenAICompatibleClient,
    ProviderConfig,
    create_client,
)


def test_ollama_client_lists_models(monkeypatch) -> None:
    class Response:
        status_code = 200
        text = ""

        @staticmethod
        def json():
            return {"models": [{"name": "gemma3:latest"}, {"name": "qwen2.5-coder:7b"}]}

    def fake_get(url, **kwargs):
        assert url == "http://ollama.test/api/tags"
        return Response()

    monkeypatch.setattr("bb_code.model_router.requests.get", fake_get)
    client = OllamaClient(base_url="http://ollama.test", model="gemma3:latest")

    assert client.list_models() == ["gemma3:latest", "qwen2.5-coder:7b"]


def test_openai_compatible_client_requires_api_key_env(monkeypatch) -> None:
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    client = OpenAICompatibleClient(
        base_url="https://api.example.com/v1",
        model="example",
        api_key_env_var="REMOTE_API_KEY",
    )

    try:
        client.generate("hello")
    except ModelError as exc:
        assert "REMOTE_API_KEY" in str(exc)
    else:
        raise AssertionError("Expected missing API key to fail")


def test_openai_compatible_client_posts_chat_completion(monkeypatch) -> None:
    calls = []

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"choices": [{"message": {"content": "ok"}}]}

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setenv("REMOTE_API_KEY", "test-key-value")
    monkeypatch.setattr("bb_code.model_router.requests.post", fake_post)
    client = OpenAICompatibleClient(
        base_url="https://api.example.com/v1",
        model="example",
        api_key_env_var="REMOTE_API_KEY",
    )

    assert client.generate("hello") == "ok"
    assert calls[0][0] == "https://api.example.com/v1/chat/completions"
    assert calls[0][1]["json"]["model"] == "example"
    assert calls[0][1]["headers"]["Authorization"] == "Bearer test-key-value"


def test_openai_compatible_client_lists_models(monkeypatch) -> None:
    calls = []

    class Response:
        status_code = 200
        text = ""

        @staticmethod
        def json():
            return {"data": [{"id": "gpt-4.1"}, {"id": "gpt-4.1-mini"}]}

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setenv("REMOTE_API_KEY", "test-key-value")
    monkeypatch.setattr("bb_code.model_router.requests.get", fake_get)
    client = OpenAICompatibleClient(
        base_url="https://api.example.com/v1",
        model="gpt-4.1",
        api_key_env_var="REMOTE_API_KEY",
    )

    assert client.list_models() == ["gpt-4.1", "gpt-4.1-mini"]
    assert calls[0][0] == "https://api.example.com/v1/models"
    assert calls[0][1]["headers"]["Authorization"] == "Bearer test-key-value"


def test_anthropic_client_requires_api_key_env(monkeypatch) -> None:
    monkeypatch.delenv("CLAUDE_API_KEY", raising=False)
    client = AnthropicClient(model="claude-sonnet-5", api_key_env_var="CLAUDE_API_KEY")

    try:
        client.generate("hello")
    except ModelError as exc:
        assert "CLAUDE_API_KEY" in str(exc)
    else:
        raise AssertionError("Expected missing API key to fail")


def test_anthropic_client_posts_messages(monkeypatch) -> None:
    calls = []

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"content": [{"type": "text", "text": "ok"}]}

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setenv("CLAUDE_API_KEY", "test-key-value")
    monkeypatch.setattr("bb_code.model_router.requests.post", fake_post)
    client = AnthropicClient(model="claude-sonnet-5", api_key_env_var="CLAUDE_API_KEY")

    assert client.generate("hello") == "ok"
    assert calls[0][0] == "https://api.anthropic.com/v1/messages"
    assert calls[0][1]["json"]["model"] == "claude-sonnet-5"
    assert calls[0][1]["headers"]["x-api-key"] == "test-key-value"


def test_anthropic_client_lists_models(monkeypatch) -> None:
    class Response:
        status_code = 200
        text = ""

        @staticmethod
        def json():
            return {"data": [{"id": "claude-sonnet-5"}, {"id": "claude-opus-5"}]}

    def fake_get(url, **kwargs):
        assert url == "https://api.anthropic.com/v1/models"
        return Response()

    monkeypatch.setenv("CLAUDE_API_KEY", "test-key-value")
    monkeypatch.setattr("bb_code.model_router.requests.get", fake_get)
    client = AnthropicClient(api_key_env_var="CLAUDE_API_KEY")

    assert client.list_models() == ["claude-opus-5", "claude-sonnet-5"]


def test_create_client_dispatches_by_provider() -> None:
    ollama = create_client(ProviderConfig(provider="ollama", base_url="", model="", api_key_env_var=""))
    assert isinstance(ollama, OllamaClient)

    anthropic = create_client(
        ProviderConfig(provider="anthropic", base_url="", model="claude-sonnet-5", api_key_env_var="ANTHROPIC_API_KEY")
    )
    assert isinstance(anthropic, AnthropicClient)

    openai = create_client(
        ProviderConfig(
            provider="openai",
            base_url="https://api.openai.com/v1",
            model="gpt-4.1",
            api_key_env_var="OPENAI_API_KEY",
        )
    )
    assert isinstance(openai, OpenAICompatibleClient)


def test_create_client_requires_base_url_for_openai_compatible() -> None:
    config = ProviderConfig(provider="openai-compatible", base_url="", model="x", api_key_env_var="KEY")
    try:
        create_client(config)
    except ModelError as exc:
        assert "base URL" in str(exc)
    else:
        raise AssertionError("Expected missing base URL to fail")


class _Resp:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.text = data, status, ""

    def json(self):
        return self._data


def _fake_ollama(monkeypatch, models, show_params=""):
    from bb_code import model_router

    sent = {}

    def fake_get(url, timeout=None):
        return _Resp({"models": [{"name": m} for m in models]})

    def fake_post(url, json=None, timeout=None):
        if url.endswith("/api/show"):
            return _Resp({"parameters": show_params})
        sent.update(json)
        return _Resp({"response": '{"status": "applied", "edits": []}'})

    monkeypatch.setattr(model_router.requests, "get", fake_get)
    monkeypatch.setattr(model_router.requests, "post", fake_post)
    return sent


def test_ollama_keeps_a_64k_models_own_context(monkeypatch):
    from bb_code.model_router import OllamaClient

    sent = _fake_ollama(monkeypatch, ["qwen3.5-9b-64k:latest"], "num_ctx 65536\ntop_k 20")
    OllamaClient(model="qwen3.5-9b-64k:latest").generate("hi")
    assert "num_ctx" not in sent["options"]  # never shrink the model's own 64k window
    assert sent["think"] is False


def test_ollama_defaults_to_16k_context_and_explicit_overrides(monkeypatch):
    from bb_code.model_router import DEFAULT_NUM_CTX, OllamaClient

    sent = _fake_ollama(monkeypatch, ["qwen3.5:9b"])
    OllamaClient(model="qwen3.5:9b").generate("hi")
    assert sent["options"]["num_ctx"] == DEFAULT_NUM_CTX == 16384
    OllamaClient(model="qwen3.5:9b", num_ctx=32768, think=True).generate("hi")
    assert sent["options"]["num_ctx"] == 32768 and sent["think"] is True


def test_ollama_json_mode_and_latest_tag(monkeypatch):
    from bb_code.model_router import OllamaClient, generate_json

    sent = _fake_ollama(monkeypatch, ["gemma3:latest"])
    client = OllamaClient(model="gemma3")
    generate_json(client, "edits please")
    assert sent["format"] == "json" and sent["model"] == "gemma3:latest"


def test_generate_json_falls_back_for_clients_without_json_mode():
    from bb_code.model_router import generate_json

    class Plain:
        def generate(self, prompt):
            return "ok"

    assert generate_json(Plain(), "x") == "ok"


def test_settings_from_env(monkeypatch, tmp_path):
    from bb_code.settings import resolve_settings

    monkeypatch.setenv("BB_CODE_THINK", "true")
    monkeypatch.setenv("BB_CODE_NUM_CTX", "32768")
    s = resolve_settings(tmp_path)
    assert s.think is True and s.num_ctx == 32768
    cfg = s.provider_config()
    assert cfg.think is True and cfg.num_ctx == 32768
