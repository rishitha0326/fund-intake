"""Replay eval: every golden fixture through the recorded cassettes, no API calls.

Thresholds: 100% on money and dates, at least 90% on text fields. If a fixture
misses, fix the prompt (bump EXTRACTION_PROMPT_VERSION and re-record), never the
golden file.
"""
import pytest

from eval_extraction import score
from extraction_text import extract_pages
from extractor import extract_document, get_extraction_client
from fixtures import GOLDEN_FIXTURES


@pytest.mark.parametrize("name", sorted(GOLDEN_FIXTURES))
def test_replay_meets_thresholds(name, tmp_path):
    pdf, expected = GOLDEN_FIXTURES[name]()
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(pdf)
    result = extract_document(expected["doc_type"], extract_pages(path), pdf, get_extraction_client("replay"))
    report = score(result.extraction, expected)
    print(f"\n{name}: {report.summary()}")
    for m in report.mismatches:
        print(f"  {m}")
    assert report.money_accuracy == 1.0, report.mismatches
    assert report.date_accuracy == 1.0, report.mismatches
    assert report.text_accuracy >= 0.9, report.mismatches
