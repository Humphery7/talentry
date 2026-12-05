"""One Gemini client per user key, for the career service.

There is deliberately no global fallback key: every AI call acts for a user and
must be given that user's own key (see `services.ai_keys`).
"""

from __future__ import annotations

import json
from typing import Any

from google import genai
from google.genai import types

from config.settings import settings
from services.ai_keys import MissingApiKey

_clients: dict[str, genai.Client] = {}


def get_client(api_key: str) -> genai.Client:
    client = _clients.get(api_key)
    if client is None:
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=settings.GEMINI_TIMEOUT_MS,
                retry_options=types.HttpRetryOptions(
                    attempts=settings.GEMINI_ATTEMPTS,
                    initial_delay=0.5,
                    max_delay=8.0,
                ),
            ),
        )
        _clients[api_key] = client
    return client


def generate_json(
    *,
    api_key: str | None,
    input: str,
    system_instruction: str,
    schema: dict[str, Any],
    model: str | None = None,
    temperature: float | None = None,
) -> Any:
    """Ask Gemini for JSON that follows `schema` and parse it."""
    if not api_key:
        raise MissingApiKey()
    call: dict[str, Any] = {
        "model": model or settings.GEMINI_MODEL,
        "input": input,
        "system_instruction": system_instruction,
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": schema,
        },
        "response_mime_type": "application/json",
        "store": False,
    }
    if temperature is not None:
        call["generation_config"] = {"temperature": temperature}
    interaction = get_client(api_key).interactions.create(**call)
    return json.loads(interaction.output_text or "")
