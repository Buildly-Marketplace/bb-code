import pytest

from bb_code import plan_retry
from bb_code.model_router import ModelError, ModelTimeoutError, OllamaClient


@pytest.mark.parametrize("outcome", ["success", "stall", "twice", "other", "long"])
def test_bounded_retry(monkeypatch: pytest.MonkeyPatch, outcome: str) -> None:
    calls = []

    def fake(self: OllamaClient, prompt: str) -> str:
        calls.append((self, prompt))
        if outcome == "other":
            raise ModelError("offline")
        if outcome == "twice" or outcome != "success" and len(calls) == 1:
            raise ModelTimeoutError("timeout")
        return "ok"

    monkeypatch.setattr(OllamaClient, "generate", fake)
    client = OllamaClient(timeout_seconds=600, num_ctx=16384, think=True)

    def run() -> tuple[str, bool]:
        return plan_retry.generate(
            client, "large snapshot", "x" * 7100 if outcome == "long" else "task", "history"
        )

    if outcome in ("twice", "other", "long"):
        with pytest.raises(ModelError):
            run()
    else:
        assert run() == ("ok", outcome == "stall")
    assert calls[0][0].timeout_seconds == 90
    assert len(calls) == (2 if outcome in ("twice", "stall") else 1)
    if len(calls) == 2:
        second, text = calls[1]
        assert second.num_ctx == 4096 and not second.think and second.model == client.model
        assert "snapshot" not in text.split("reference only.")[-1] and text.endswith("task")
