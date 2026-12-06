"""extract_document with fake clients: validation, retry, request shape."""
import base64

import pytest

import config
from extraction_text import PageText
from extractor import (
    EXTRACTION_PROMPT_VERSION,
    SYSTEM_PROMPT,
    TOOL_NAME,
    ExtractionError,
    extract_document,
)
from fakes import SequenceClient, extraction_input, extraction_response, text_only_response
from fixtures import GOLDEN_FIXTURES, make_image_only_pdf


@pytest.fixture
def golden():
    _, expected = GOLDEN_FIXTURES["capital_call_granite"]()
    return expected


def _pages(*texts):
    return [PageText(i, t, len(t), len(t) >= 20) for i, t in enumerate(texts, start=1)]


PAGES = _pages("Capital Call Notice No. 4 for Alder Family Trust", "Wire instructions and contact details here")


def _text_of(call):
    return "\n".join(b["text"] for b in call["messages"][0]["content"] if b["type"] == "text")


def test_valid_response_returns_model_and_prompt_version(golden):
    client = SequenceClient(extraction_response(extraction_input(golden), response_id="msg_ok"))
    result = extract_document("capital_call", PAGES, b"%PDF", client)
    assert result.model == config.EXTRACTION_MODEL == "claude-sonnet-5-5"
    assert result.prompt_version == EXTRACTION_PROMPT_VERSION == "2026-12-06.1"
    assert result.response_id == "msg_ok"
    assert result.extraction.total_called_amount.value == "106250.00"
    assert len(client.calls) == 1


def test_request_shape(golden):
    client = SequenceClient(extraction_response(extraction_input(golden)))
    extract_document("capital_call", PAGES, b"%PDF", client)
    call = client.calls[0]
    assert call["model"] == "claude-sonnet-5-5"
    assert call["system"] == SYSTEM_PROMPT
    assert [t["name"] for t in call["tools"]] == [TOOL_NAME]
    assert call["tools"][0]["strict"] is True
    # Forced tool_choice is rejected by claude-sonnet-5-5; the request uses auto.
    assert call["tool_choice"] == {"type": "auto"}
    for rule in ("Never calculate", "null", "without commas or currency symbols", "exact quote", "match the document exactly"):
        assert rule in SYSTEM_PROMPT


def test_invalid_response_is_retried_and_can_succeed(golden):
    bad = extraction_input(golden)
    bad["total_called_amount"]["value"] = "106,250.00"
    client = SequenceClient(extraction_response(bad), extraction_response(extraction_input(golden)))
    result = extract_document("capital_call", PAGES, b"%PDF", client)
    assert result.extraction.total_called_amount.value == "106250.00"
    assert len(client.calls) == 2
    retry_text = _text_of(client.calls[1])
    assert "rejected by validation" in retry_text and "total_called_amount" in retry_text


def test_missing_tool_call_is_retried(golden):
    client = SequenceClient(text_only_response("Here are the fields..."),
                            extraction_response(extraction_input(golden)))
    extract_document("capital_call", PAGES, b"%PDF", client)
    assert len(client.calls) == 2


def test_two_invalid_responses_raise(golden):
    bad = extraction_input(golden)
    bad["due_date"]["value"] = "12/01/2026"
    client = SequenceClient(extraction_response(bad), extraction_response(bad))
    with pytest.raises(ExtractionError, match="due_date"):
        extract_document("capital_call", PAGES, b"%PDF", client)
    assert len(client.calls) == 2


def test_refusal_raises_without_retry():
    from types import SimpleNamespace
    client = SequenceClient(SimpleNamespace(content=[], stop_reason="refusal", id="m"))
    with pytest.raises(ExtractionError, match="refusal"):
        extract_document("capital_call", PAGES, b"%PDF", client)
    assert len(client.calls) == 1


def test_every_page_is_labeled_and_untruncated(golden):
    long_text = "Management Fee line " * 2000
    pages = _pages("first page text with enough characters", "", long_text)
    pages[1] = PageText(2, "", 0, False)
    client = SequenceClient(extraction_response(extraction_input(golden)))
    extract_document("capital_call", pages, b"%PDF", client)
    text = _text_of(client.calls[0])
    for n in (1, 2, 3):
        assert f"--- Page {n} ---" in text
    assert long_text.strip() in text
    assert not any(b["type"] == "document" for b in client.calls[0]["messages"][0]["content"])


def test_image_only_pdf_sends_document_block_and_no_page_text(golden):
    pdf = make_image_only_pdf(2)
    pages = [PageText(1, "", 0, False), PageText(2, "", 0, False)]
    client = SequenceClient(extraction_response(extraction_input(golden)))
    extract_document("capital_call", pages, pdf, client)
    content = client.calls[0]["messages"][0]["content"]
    docs = [b for b in content if b["type"] == "document"]
    assert len(docs) == 1
    assert base64.standard_b64decode(docs[0]["source"]["data"]) == pdf
    assert "--- Page" not in _text_of(client.calls[0])


def test_unsupported_type_rejected():
    with pytest.raises(ExtractionError):
        extract_document("unsupported", PAGES, b"%PDF", SequenceClient())
