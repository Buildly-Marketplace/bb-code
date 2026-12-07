"""Isolated, cancellable Ollama preparation worker (no model inference)."""
import json
import os

from .opencode_runner import prepare_model, runtime_config
from .settings import AgentSettings

if __name__ == "__main__":
    settings = AgentSettings.from_dict(json.loads(os.environ.pop("BB_CODE_PREPARE_SETTINGS")))
    print(json.dumps(prepare_model(settings, runtime_config(settings))))
