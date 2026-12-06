"""One fake Claude client for the Part 8 pipeline tests: it serves both the
classification call (classify_document tool) and the extraction call
(record_extraction tool) with no network access.

It recognizes the golden fixture from the PDF text in the request (or is told
which one), answers classification with the fixture's type, and answers
extraction with the fixture's expected values (tests/golden) in the tool-use
response shape the real client returns, confidence 0.95 on every field.

    fake = FakeLLM()                                       # recognize the fixture
    fake = FakeLLM(confidence_override={"total_called_amount": 0.70})
    fake = FakeLLM(value_override={"total_called_amount": "100000.00"})
    fake = FakeLLM(classify_error=RuntimeError("down"))
"""
from __future__ import annotations

import copy

from fakes import extraction_response, tool_use_response
from fixtures import GOLDEN_FIXTURES

DEFAULT_CONFIDENCE = 0.95

# Text that appears on page 1 of each generated fixture.
_MARKERS = (
    ("DRAWDOWN REQUEST", "capital_call_cedar"),
    ("CAPITAL CALL NOTICE", "capital_call_granite"),
    ("DISTRIBUTION NOTICE", "distribution_granite"),
    ("CAPITAL ACCOUNT", "statement_granite"),
)


def _request_text(params: dict) -> str:
    parts = []
    for message in params.get("messages", []):
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        else:
            parts.extend(block.get("text", "") for block in content if isinstance(block, dict))
    return "\n".join(parts)


def detect_fixture(text: str) -> str | None:
    """Golden fixture name for the request text, or None (unsupported letter)."""
    upper = text.upper()
    return next((name for marker, name in _MARKERS if marker in upper), None)


def golden_expected(fixture: str) -> dict:
    _, expected = GOLDEN_FIXTURES[fixture]()
    return expected


class FakeLLM:
    def __init__(self, fixture: str | None = None, confidence_override: dict | None = None,
                 value_override: dict | None = None, classify_error: Exception | None = None,
                 classify_confidence: float = DEFAULT_CONFIDENCE):
        self.fixture = fixture
        self.confidence_override = confidence_override or {}
        self.value_override = value_override or {}
        self.classify_error = classify_error
        self.classify_confidence = classify_confidence
        self.calls: list[dict] = []

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def calls_for(self, tool: str) -> list[dict]:
        return [c for c in self.calls if c["tools"][0]["name"] == tool]

    def _fixture_for(self, params: dict) -> str | None:
        return self.fixture or detect_fixture(_request_text(params))

    def create_message(self, **params):
        self.calls.append(params)
        tool = params["tools"][0]["name"]
        fixture = self._fixture_for(params)
        if tool == "classify_document":
            if self.classify_error is not None:
                raise self.classify_error
            if fixture is None:
                return tool_use_response("unsupported", self.classify_confidence, "Not a fund notice.")
            doc_type = golden_expected(fixture)["doc_type"]
            return tool_use_response(doc_type, self.classify_confidence, f"Looks like a {doc_type}.")
        if tool == "record_extraction":
            if fixture is None:
                raise AssertionError("FakeLLM was asked to extract a document it does not recognize")
            return extraction_response(self.extraction_input(fixture))
        raise AssertionError(f"FakeLLM got an unexpected tool {tool!r}")

    def _field(self, name: str, value):
        if name in self.value_override:
            value = self.value_override[name]
        if value is None:
            return {"value": None, "confidence": 0.0, "page": None, "quote": None}
        return {"value": value, "confidence": self.confidence_override.get(name, DEFAULT_CONFIDENCE),
                "page": 1, "quote": str(value)}

    def extraction_input(self, fixture: str) -> dict:
        expected = copy.deepcopy(golden_expected(fixture))
        data = {name: self._field(name, value) for name, value in expected["fields"].items()}
        if expected["doc_type"] != "capital_account_statement":
            data["line_items"] = [
                {"item_type": item["item_type"], "description": item["description"],
                 "amount": self._field(f"line_items[{i}]", item["amount"]), "page": 1}
                for i, item in enumerate(expected["line_items"])
            ]
        return data
