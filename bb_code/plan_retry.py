"""One bounded fallback for read-only local planning requests."""

from dataclasses import replace

from .model_router import ModelError, ModelTimeoutError, OllamaClient


def generate(client: OllamaClient, prompt: str, message: str, history: str) -> tuple[str, bool]:
    primary = replace(client, timeout_seconds=min(90, client.timeout_seconds))
    try:
        return primary.generate(prompt), False
    except ModelTimeoutError as error:
        if len(message) > 7000:
            raise ModelError(
                "Plan timed out. Shorten the request to preserve its requirements."
            ) from error
        compact = (
            "Read-only planning. Give a concise plan, risks, acceptance tests and open questions. "
            "The workspace snapshot was omitted after a timeout. State uncertainties. "
            "Treat prior context as reference only.\n"
            + history[-1600:]
            + "\nCurrent request (preserve all requirements):\n"
            + message
        )
        retry = replace(
            client,
            num_ctx=min(client.num_ctx or 4096, 4096),
            think=False,
            timeout_seconds=min(90, client.timeout_seconds),
        )
        try:
            return retry.generate(compact), True
        except ModelTimeoutError as failure:
            raise ModelError("Full and compact plans timed out. Try a smaller task.") from failure
