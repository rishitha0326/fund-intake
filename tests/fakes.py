"""Test doubles for the Claude client. Nothing here imports the Anthropic SDK client."""
from types import SimpleNamespace


def tool_use_response(doc_type, confidence, reason="test reason", name="classify_document"):
    block = SimpleNamespace(
        type="tool_use", id="toolu_test", name=name,
        input={"doc_type": doc_type, "confidence": confidence, "reason": reason},
    )
    return SimpleNamespace(content=[block], stop_reason="tool_use")


def text_only_response(text="I think this is a capital call."):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn")


class FakeClassifierClient:
    """Stands in for llm.LLMClient. Returns a preset response (or raises) and
    records every request so tests can inspect it or count calls."""

    def __init__(self, doc_type="capital_call", confidence=0.95, reason="test reason",
                 response=None, error=None):
        self.response = response if response is not None else tool_use_response(doc_type, confidence, reason)
        self.error = error
        self.calls: list[dict] = []

    def create_message(self, **params):
        self.calls.append(params)
        if self.error is not None:
            raise self.error
        return self.response

    @property
    def call_count(self) -> int:
        return len(self.calls)
