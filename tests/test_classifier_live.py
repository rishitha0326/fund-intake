"""Live check against the real claude-haiku-5-5. Costs a few cents.

Skipped unless RUN_LIVE=1 and ANTHROPIC_API_KEY are set:
    cd backend && RUN_LIVE=1 pytest ../tests -m live -q
"""
import os

import pytest

import config
import llm
from classifier import classify_document, decide_status
from extraction_text import extract_pages
from fixtures import CLASSIFICATION_FIXTURES

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("RUN_LIVE") != "1" or not config.ANTHROPIC_API_KEY,
        reason="live test: set RUN_LIVE=1 and ANTHROPIC_API_KEY",
    ),
]


@pytest.mark.parametrize("expected", sorted(CLASSIFICATION_FIXTURES))
def test_haiku_classifies_fixture(expected, tmp_path):
    pdf = CLASSIFICATION_FIXTURES[expected]()
    path = tmp_path / f"{expected}.pdf"
    path.write_bytes(pdf)

    result = classify_document(extract_pages(path), pdf, llm.get_client())
    print(f"\n{expected}: {result}")

    assert result.doc_type == expected
    assert 0 <= result.confidence <= 1
    assert len(result.reason) <= 200
    status, _ = decide_status(result)
    assert status == ("rejected" if expected == "unsupported" else "uploaded")
