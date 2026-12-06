"""Part 6 report behaviour (tests 23-26), the code registry and the rules doc."""
import json
import re
from datetime import date
from pathlib import Path

import pytest

from validation import Finding, Severity, ValidationReport, all_codes, validate_extraction
from validation_cases import CONFIG, clean, codes, run, set_field

DOC = Path(__file__).resolve().parent.parent / "docs" / "validation_rules.md"


def test_23_warnings_only_need_review_without_errors():
    r = ValidationReport([Finding("zero_call", Severity.WARNING, "total_called_amount", "zero")])
    assert (r.needs_review, r.has_errors) == (True, False)
    assert (ValidationReport().needs_review, ValidationReport().has_errors) == (False, False)


def test_24_one_error_means_has_errors():
    r = ValidationReport([
        Finding("zero_call", Severity.WARNING, "total_called_amount", "zero"),
        Finding("invalid_currency", Severity.ERROR, "currency", "bad"),
    ])
    assert r.has_errors and r.needs_review


def test_25_shared_and_type_rules_are_collected_in_one_run():
    ext = clean("capital_call")
    set_field(ext, "currency", "usd")  # shared, error
    set_field(ext, "fund_name", None, confidence=0.0)  # shared, error
    set_field(ext, "due_date", date(2026, 11, 1))  # type, error
    set_field(ext, "total_called_amount", 1)  # type, error
    set_field(ext, "account_number", confidence=0.5)  # shared, warning
    assert sorted(codes(run("capital_call", ext))) == sorted([
        "missing_required_field", "low_confidence_field", "invalid_currency",
        "due_before_notice", "call_total_mismatch"])


def test_26_to_dict_round_trips_through_json():
    ext = set_field(clean("capital_call"), "currency", "usd")
    set_field(ext, "fund_name", None)
    report = run("capital_call", ext)
    data = json.loads(json.dumps(report.to_dict()))
    assert data == report.to_dict()
    assert ValidationReport.from_dict(data) == report
    assert data["has_errors"] is True and data["findings"][0].keys() == {"code", "severity", "field", "message"}


def test_unknown_doc_type_is_a_programming_error():
    with pytest.raises(ValueError):
        validate_extraction("unsupported", {}, 1, CONFIG, date(2026, 12, 6))


def test_codes_are_unique_snake_case():
    assert all(re.fullmatch(r"[a-z]+(_[a-z]+)*", c) for c in all_codes())


def test_rules_doc_lists_every_code_with_its_severity():
    """docs/validation_rules.md must stay in sync with the rule modules."""
    rows = re.findall(r"^\|\s*`([a-z_]+)`\s*\|\s*(error|warning)\s*\|", DOC.read_text(), flags=re.M)
    documented = dict(rows)
    documented.pop("ending_capital_negative", None)  # documented as covered by negative_amount
    assert documented == {code: sev.value for code, sev in all_codes().items()}
