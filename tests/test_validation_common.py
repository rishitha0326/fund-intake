"""Part 6 shared checks (tests 1-8), plus the raw-JSON path into the validator."""
from datetime import date

import pytest

from parse_extraction import flatten_for_validation
from validation import Severity
from validation_cases import TODAY, by_code, clean, codes, run, set_field


def test_1_clean_capital_call_has_no_findings():
    assert run("capital_call", clean("capital_call")).findings == []


@pytest.mark.parametrize("doc_type", ["capital_call", "distribution", "capital_account_statement"])
def test_every_clean_builder_has_no_findings(doc_type):
    assert run(doc_type, clean(doc_type)).findings == []


def test_2_null_fund_name_is_missing_required_field():
    ext = set_field(clean("capital_call"), "fund_name", None, confidence=0.0)
    [f] = by_code(run("capital_call", ext), "missing_required_field")
    assert (f.severity, f.field) == (Severity.ERROR, "fund_name")


def test_missing_key_counts_as_missing_and_money_and_dates_are_required():
    ext = clean("capital_call")
    del ext["due_date"]
    ext["commitment_amount_cents"] = None
    fields = {f.field for f in by_code(run("capital_call", ext), "missing_required_field")}
    assert fields == {"due_date", "commitment_amount"}


def test_round_number_is_not_required():
    ext = set_field(clean("capital_call"), "round_number", None)
    assert run("capital_call", ext).findings == []


def test_3_low_confidence_is_a_warning_but_null_values_are_excluded():
    ext = set_field(clean("capital_call"), "total_called_amount", confidence=0.80)
    [f] = by_code(run("capital_call", ext), "low_confidence_field")
    assert (f.severity, f.field) == (Severity.WARNING, "total_called_amount")

    ext = set_field(clean("capital_call"), "total_called_amount", None, confidence=0.0)
    report = run("capital_call", ext)
    assert by_code(report, "low_confidence_field") == []
    assert [f.field for f in by_code(report, "missing_required_field")] == ["total_called_amount"]


def test_threshold_is_inclusive_and_line_items_are_checked():
    ext = set_field(clean("capital_call"), "fund_name", confidence=0.85)
    ext["line_items"][1]["confidence"] = 0.5
    [f] = by_code(run("capital_call", ext), "low_confidence_field")
    assert f.field == "line_items[1].amount"


@pytest.mark.parametrize("currency", ["usd", "USDT", "US", "", 840])
def test_4_invalid_currency(currency):
    ext = set_field(clean("capital_call"), "currency", currency)
    [f] = by_code(run("capital_call", ext), "invalid_currency")
    assert (f.severity, f.field) == (Severity.ERROR, "currency")


def test_5_negative_amount():
    ext = set_field(clean("distribution"), "return_of_capital_amount", -100)
    [f] = by_code(run("distribution", ext), "negative_amount")
    assert (f.severity, f.field) == (Severity.ERROR, "return_of_capital_amount")


def test_negative_fee_line_item_is_an_error():
    ext = clean("distribution")
    ext["line_items"][2]["amount_cents"] = -2_500
    assert "line_items[2].amount" in {f.field for f in by_code(run("distribution", ext), "negative_amount")}


def test_negative_ending_capital_is_reported_once_as_negative_amount():
    ext = set_field(clean("capital_account_statement"), "ending_capital_amount", -1)
    assert codes(run("capital_account_statement", ext)) == ["negative_amount"]


def test_amount_precision_on_fractional_cents():
    from decimal import Decimal

    ext = set_field(clean("capital_call"), "commitment_amount", Decimal("100000000.5"))
    [f] = by_code(run("capital_call", ext), "amount_precision")
    assert (f.severity, f.field) == (Severity.ERROR, "commitment_amount")


def test_6_future_notice_date_but_today_is_allowed():
    ext = set_field(clean("capital_call"), "notice_date", date(2026, 12, 7))
    [f] = by_code(run("capital_call", ext), "future_date")
    assert (f.severity, f.field) == (Severity.ERROR, "notice_date")

    ext = set_field(clean("capital_call"), "notice_date", TODAY)
    ext = set_field(ext, "due_date", TODAY)
    assert by_code(run("capital_call", ext), "future_date") == []


def test_future_due_and_payment_dates_are_allowed():
    ext = set_field(clean("capital_call"), "due_date", date(2027, 1, 15))
    assert run("capital_call", ext).findings == []
    ext = set_field(clean("distribution"), "payment_date", date(2027, 1, 15))
    assert run("distribution", ext).findings == []


def test_future_statement_date_is_an_error():
    ext = set_field(clean("capital_account_statement"), "as_of_date", date(2026, 12, 31))
    assert codes(run("capital_account_statement", ext)) == ["future_date"]


def test_today_override_from_config_is_used_when_no_today_is_passed():
    from types import SimpleNamespace

    from validation import validate_extraction

    ext = set_field(clean("capital_call"), "notice_date", date(2026, 12, 7))
    cfg = SimpleNamespace(FIELD_CONFIDENCE_THRESHOLD=0.85, TODAY_OVERRIDE=date(2026, 12, 31))
    assert by_code(validate_extraction("capital_call", ext, 2, cfg), "future_date") == []
    assert by_code(validate_extraction("capital_call", ext, 2, cfg, today=TODAY), "future_date") != []


def test_7_non_iso_date_string_is_unparseable():
    ext = set_field(clean("capital_call"), "notice_date", "12/06/2026")
    report = run("capital_call", ext)
    [f] = by_code(report, "unparseable_date")
    assert (f.severity, f.field) == (Severity.ERROR, "notice_date")
    assert by_code(report, "due_before_notice") == []  # no comparison against an unparsed date


def test_iso_string_dates_are_accepted():
    ext = set_field(clean("capital_call"), "notice_date", "2026-11-14")
    assert run("capital_call", ext).findings == []


def test_8_page_out_of_range_is_a_warning():
    ext = set_field(clean("capital_call"), "fund_name", page=9)
    [f] = by_code(run("capital_call", ext, page_count=3), "page_out_of_range")
    assert (f.severity, f.field) == (Severity.WARNING, "fund_name")


def test_raw_stored_json_flows_through_flatten_for_validation():
    """The real input path: stored extraction JSON (money strings) to findings, without raising."""
    raw = {
        "fund_name": {"value": "Fund", "confidence": 0.99, "page": 1, "quote": "Fund"},
        "investor_name": {"value": "Investor", "confidence": 0.99, "page": 1, "quote": "Investor"},
        "account_number": {"value": "A-1", "confidence": 0.99, "page": 1, "quote": "A-1"},
        "notice_date": {"value": "12/06/2026", "confidence": 0.99, "page": 1, "quote": "x"},
        "due_date": {"value": "2026-12-01", "confidence": 0.99, "page": 1, "quote": "x"},
        "round_number": {"value": 1, "confidence": 0.99, "page": 1, "quote": "1"},
        "commitment_amount": {"value": "1000.005", "confidence": 0.99, "page": 1, "quote": "x"},
        "total_called_amount": {"value": "100.00", "confidence": 0.99, "page": 1, "quote": "x"},
        "currency": {"value": "USD", "confidence": 0.99, "page": 1, "quote": "USD"},
        "line_items": [{"item_type": "capital_call", "description": "Call",
                        "amount": {"value": "100.00", "confidence": 0.99, "page": 1, "quote": "x"},
                        "page": 1}],
    }
    flat = flatten_for_validation(raw)
    assert flat["total_called_amount_cents"] == 10_000 and flat["due_date"] == date(2026, 12, 1)
    assert set(codes(run("capital_call", flat))) == {"unparseable_date", "amount_precision"}
