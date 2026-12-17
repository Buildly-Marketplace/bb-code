"""Project-scoped, single-request issue fallback."""

import hashlib
import json
import re

import requests

from . import providers, usage
from .repository import target


def policy(root, scope, module, provider):
    if provider not in ("openai", "anthropic"):
        raise ValueError("Choose openai or anthropic")
    model = providers.profiles()[provider]["model"]
    if not model:
        raise ValueError("Set the provider model in Settings first")
    key = [str(root.resolve()), target(root), scope, module, provider, model]
    path = providers.data_directory() / (
        "fallback-" + hashlib.sha256(json.dumps(key).encode()).hexdigest() + ".json"
    )
    return path, key


def fallback(root, scope, module, provider="", once=False, *, review=False):
    if not provider:
        return None
    if review:
        if not once or provider not in ("openai", "anthropic"):
            raise ValueError("Review requires explicit approval")
        path, key = None, [providers.profiles()[provider]["model"]]
        if not key[-1]:
            raise ValueError("Configure a reviewer model first")
    else:
        path, key = policy(root, scope, module, provider)

    def call(prompt):
        if not once and (not path.exists() or json.loads(path.read_text()) != key):
            raise ValueError("API fallback requires explicit approval")
        if len(prompt) > 25000 or re.search(
            r"(?i)-----BEGIN .*PRIVATE KEY|(?:password|secret|api[_-]?key|access_token)\s*[:=]|gh[pousr]_|github_pat_|sk-[a-z0-9-]{15}",
            prompt,
        ):
            raise ValueError("Blocked potentially sensitive or oversized API input")
        token = providers.credential(provider)
        if not token:
            raise ValueError("No API key configured")
        model = key[-1]
        if provider == "openai":
            endpoint = "https://api.openai.com/v1/responses"
            headers = {"Authorization": "Bearer " + token}
            payload = {
                "model": model,
                "input": prompt,
                "store": False,
                "max_output_tokens": 1800,
            }
        else:
            endpoint = "https://api.anthropic.com/v1/messages"
            headers = {"x-api-key": token, "anthropic-version": "2023-06-01"}
            payload = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 1800,
            }
        result = requests.post(
            endpoint, headers=headers, json=payload, timeout=120, allow_redirects=False
        )
        if result.status_code != 200:
            raise ValueError(f"API returned HTTP {result.status_code}")
        data = result.json()
        usage.record(
            provider,
            model,
            data.get("usage"),
            source="task-review" if review else "issue-fallback",
            workspace=str(root.resolve()),
        )
        blocks = (
            data.get("content", [])
            if provider == "anthropic"
            else [b for item in data.get("output", []) for b in item.get("content", [])]
        )
        return "".join(
            b["text"] for b in blocks if b.get("type") in ("text", "output_text")
        ), provider + "/" + model

    return call
