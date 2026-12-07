"""Thin wrapper around the Anthropic SDK.

Everything that talks to Claude takes a client as a parameter and gets the real
one from get_client(). Tests replace get_client with a fake, so no test ever
constructs the real SDK client or touches the network.
"""
from typing import Any

import config


class MissingAPIKeyError(RuntimeError):
    """ANTHROPIC_API_KEY is not configured."""


class LLMClient:
    """The small surface the app uses: one Messages API call."""

    def __init__(self, api_key: str, timeout: float = 60.0, max_retries: int = 2):
        import anthropic  # imported here so modules that only need the type stay light

        # The SDK retries connection errors, 429s and 5xx itself (max_retries).
        self._client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=max_retries)

    def create_message(self, **params: Any):
        return self._client.messages.create(**params)

    def stream_message(self, **params: Any):
        """Stream the response (no HTTP timeout on long generations) and return the
        final Message, the same object create_message returns."""
        with self._client.messages.stream(**params) as stream:
            return stream.get_final_message()


def get_client() -> LLMClient:
    key = config.ANTHROPIC_API_KEY
    if not key:
        raise MissingAPIKeyError(
            "ANTHROPIC_API_KEY is not set. Add it to backend/.env or the environment."
        )
    return LLMClient(api_key=key)
