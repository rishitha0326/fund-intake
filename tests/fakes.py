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


# ---- Part 5 extraction doubles -------------------------------------------------

def field(value, page=1, confidence=0.99, quote=None):
    return {"value": value, "confidence": confidence if value is not None else 0.0,
            "page": page if value is not None else None,
            "quote": (quote if quote is not None else str(value)) if value is not None else None}


def extraction_input(expected: dict) -> dict:
    """A valid record_extraction tool input that reproduces a golden dict exactly."""
    data = {name: field(value) for name, value in expected["fields"].items()}
    if expected["doc_type"] != "capital_account_statement":
        data["line_items"] = [
            {"item_type": i["item_type"], "description": i["description"],
             "amount": field(i["amount"]), "page": 1}
            for i in expected["line_items"]
        ]
    return data


def extraction_response(tool_input, response_id="msg_test", name="record_extraction"):
    block = SimpleNamespace(type="tool_use", id="toolu_x", name=name, input=tool_input)
    return SimpleNamespace(id=response_id, content=[block], stop_reason="tool_use",
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5))


class SequenceClient:
    """Returns the given responses in order, recording each request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def create_message(self, **params):
        self.calls.append(params)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _doc_type_of_request(params) -> str:
    props = params["tools"][0]["input_schema"]["properties"]
    if "due_date" in props:
        return "capital_call"
    if "payment_date" in props:
        return "distribution"
    return "capital_account_statement"


def validation_clean_expected(doc_type: str) -> dict:
    """The golden values for doc_type, adjusted so they pass every Part 6 rule.

    Two goldens disagree with Part 6 rules (see docs/validation_rules.md):
    capital_call_granite's total includes the fee (call_total_mismatch), and
    distribution_granite stores the fee as -1250.00 (negative_amount,
    net_mismatch). The golden files are never edited; this copy is what the
    upload fake returns by default so tests about other parts end in a clean
    "processing" state.
    """
    import copy

    from fixtures import GOLDEN_FIXTURES
    _, expected = GOLDEN_FIXTURES[FakeExtractionClient.GOLDEN_BY_TYPE[doc_type]]()
    expected = copy.deepcopy(expected)
    if doc_type == "capital_call":
        expected["fields"]["total_called_amount"] = "100000.00"  # the capital_call line only
    elif doc_type == "distribution":
        for item in expected["line_items"]:
            if item["item_type"] == "fee":
                item["amount"] = item["amount"].lstrip("-")  # fees are positive
    return expected


class FakeExtractionClient:
    """Stands in for the cassette client in upload tests. Returns a valid
    extraction for whatever type is requested (the golden values adjusted to
    pass validation, see validation_clean_expected), or raises."""

    GOLDEN_BY_TYPE = {
        "capital_call": "capital_call_granite",
        "distribution": "distribution_granite",
        "capital_account_statement": "statement_granite",
    }

    def __init__(self, error=None, tool_input=None):
        self.error = error
        self.tool_input = tool_input
        self.calls: list[dict] = []

    def create_message(self, **params):
        self.calls.append(params)
        if self.error is not None:
            raise self.error
        if self.tool_input is not None:
            return extraction_response(self.tool_input)
        return extraction_response(extraction_input(validation_clean_expected(_doc_type_of_request(params))))
