"""eval_extraction.score and the golden files."""
import json
from pathlib import Path

import pytest

from eval_extraction import score
from extraction_schemas import SCHEMAS
from fakes import extraction_input
from fixtures import GOLDEN_FIXTURES

GOLDEN_DIR = Path(__file__).parent / "golden"


def _parse(expected, mutate=None):
    data = extraction_input(expected)
    if mutate:
        mutate(data)
    return SCHEMAS[expected["doc_type"]].model_validate(data)


@pytest.mark.parametrize("name", sorted(GOLDEN_FIXTURES))
def test_golden_file_matches_generator(name):
    _, expected = GOLDEN_FIXTURES[name]()
    assert json.loads((GOLDEN_DIR / f"{name}.json").read_text()) == expected


@pytest.mark.parametrize("name", sorted(GOLDEN_FIXTURES))
def test_perfect_extraction_scores_100(name):
    _, expected = GOLDEN_FIXTURES[name]()
    report = score(_parse(expected), expected)
    assert report.mismatches == []
    assert report.money_accuracy == report.date_accuracy == report.text_accuracy == 1.0


def test_one_cent_difference_is_the_mismatch():
    _, expected = GOLDEN_FIXTURES["capital_call_granite"]()

    def off_by_a_cent(d):
        d["total_called_amount"]["value"] = "106250.01"

    report = score(_parse(expected, off_by_a_cent), expected)
    assert len(report.mismatches) == 1
    m = report.mismatches[0]
    assert (m.field, m.kind, m.expected, m.actual) == ("total_called_amount", "money", "106250.00", "106250.01")
    assert report.money_accuracy < 1.0
    assert report.date_accuracy == report.text_accuracy == 1.0


def test_money_compares_on_cents_not_strings():
    _, expected = GOLDEN_FIXTURES["capital_call_granite"]()
    report = score(_parse(expected, lambda d: d["total_called_amount"].update(value="106250")), expected)
    assert report.mismatches == []


def test_text_and_date_mismatches_reported_separately():
    _, expected = GOLDEN_FIXTURES["capital_call_granite"]()

    def mutate(d):
        d["investor_name"]["value"] = "Alder Family Trust Inc."
        d["due_date"]["value"] = "2026-12-02"

    report = score(_parse(expected, mutate), expected)
    assert {m.field for m in report.mismatches} == {"investor_name", "due_date"}
    assert report.money_accuracy == 1.0
    assert report.date_accuracy == 0.5


def test_missing_line_item_counts_against_every_field():
    _, expected = GOLDEN_FIXTURES["capital_call_granite"]()
    report = score(_parse(expected, lambda d: d["line_items"].pop()), expected)
    assert {m.field for m in report.mismatches} == {
        "line_items[1].item_type", "line_items[1].description", "line_items[1].amount"}
