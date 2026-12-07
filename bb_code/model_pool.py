"""
Model pool definitions for split-model bb-code execution.
Each profile maps to a model string and approximate 4-bit VRAM footprint.
These are selected to fit an RTX 3060 12GB via Ollama.
"""

# Model pool presets tuned to single-GPU local execution.
# VRAM estimates are approximate for Q4_K_M on llama.cpp/Ollama.
MODEL_POOL = {
    "speed": {
        "model": "qwen2.5:7b",
        "display_name": "Speed Generalist",
        "approx_vram_gb": 5.5,
        "strength": "Fast outlines, tool routing, triage, intent detection.",
    },
    "code": {
        "model": "qwen2.5-coder:7b",
        "display_name": "Code Fluency",
        "approx_vram_gb": 6.0,
        "strength": "File relevance, diff-quality reasoning, API shape, tests.",
    },
    "reasoning": {
        "model": "qwen3:8b",
        "display_name": "Reasoning",
        "approx_vram_gb": 6.0,
        "strength": "Stepwise plan quality, dependency ordering, risk identification.",
    },
    "deep_reasoning": {
        "model": "deepseek-r1:14b",
        "display_name": "Deep Reasoning",
        "approx_vram_gb": 9.0,
        "strength": "Hard edge cases, architecture tradeoffs, ambiguous task analysis.",
    },
}
