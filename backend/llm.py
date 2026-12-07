"""Thin wrapper around the Anthropic SDK.

Everything that talks to Claude takes a client as a parameter and gets the real
one from get_client(). Tests replace get_client with a fake, so no test ever
constructs the real SDK client or touches the network.

Every call site uses the same rule (Part 15): an HTTP timeout of
config.MODEL_TIMEOUT_SECONDS (default 60) and one retry after
config.MODEL_RETRY_DELAY_SECONDS (2) on a connection error, timeout, 429 or 5xx.
The SDK's own retries are off. The chat client passes retry_once=False because
agent.loop._call_model applies the same rule itself (Part 13).
"""
import time
from typing import Any, Callable

import config


class MissingAPIKeyError(RuntimeError):
    """ANTHROPIC_API_KEY is not configured."""


def is_retryable(error: BaseException) -> bool:
    """Connection errors (timeouts included), 429 and 5xx. 4xx requests are not retried."""
    import anthropic

    if isinstance(error, anthropic.APIConnectionError):  # APITimeoutError is a subclass
        return True
    if isinstance(error, anthropic.APIStatusError):
        return error.status_code == 429 or error.status_code >= 500
    return False


def call_with_retry(fn: Callable[[], Any], sleep: Callable[[float], None] = time.sleep,
                    retryable: Callable[[BaseException], bool] = is_retryable):
    """Call fn; on a retryable error wait MODEL_RETRY_DELAY_SECONDS and call it once more."""
    try:
        return fn()
    except Exception as e:
        if not retryable(e):
            raise
        sleep(config.MODEL_RETRY_DELAY_SECONDS)
        return fn()


class LLMClient:
    """The small surface the app uses: one Messages API call."""

    def __init__(self, api_key: str, timeout: float | None = None, retry_once: bool = True,
                 sleep: Callable[[float], None] = time.sleep):
        import anthropic  # imported here so modules that only need the type stay light

        self.timeout = config.MODEL_TIMEOUT_SECONDS if timeout is None else timeout
        self.retry_once = retry_once
        self._sleep = sleep
        self._client = anthropic.Anthropic(api_key=api_key, timeout=self.timeout, max_retries=0)

    def _run(self, fn: Callable[[], Any]):
        return call_with_retry(fn, self._sleep) if self.retry_once else fn()

    def create_message(self, **params: Any):
        return self._run(lambda: self._client.messages.create(**params))

    def stream_message(self, **params: Any):
        """Stream the response and return the final Message, the same object
        create_message returns. The timeout applies to each read, not the whole
        generation."""
        def go():
            with self._client.messages.stream(**params) as stream:
                return stream.get_final_message()
        return self._run(go)


def get_client() -> LLMClient:
    key = config.ANTHROPIC_API_KEY
    if not key:
        raise MissingAPIKeyError(
            "ANTHROPIC_API_KEY is not set. Add it to backend/.env or the environment."
        )
    return LLMClient(api_key=key)
