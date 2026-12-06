"""Part 6 capital call rules (tests 9-14)."""
from datetime import date

from validation import Severity
from validation_cases import by_code, clean, codes, line_item, run, set_field


def cc(**changes):
    ext = clean("capital_call")
    for name, value in changes.items():
        set_field(ext, name, value)
    return run("capital_call", ext)


def test_9_due_before_notice():
    [f] = by_code(cc(due_date=date(2026, 11, 13)), "due_before_notice")
    assert (f.severity, f.field) == (Severity.ERROR, "due_date")
    assert cc(due_date=date(2026, 11, 14)).findings == []  # same day is fine


def test_10_total_not_equal_to_call_lines():
    [f] = by_code(cc(total_called_amount=9_999_999), "call_total_mismatch")
    assert (f.severity, f.field) == (Severity.ERROR, "total_called_amount")
    assert "99,999.99" in f.message and "100,000.00" in f.message


def test_11_total_may_be_calls_alone_or_calls_plus_fees():
    # Clean case: total 100,000 equals the capital_call line; the 6,250 fee is not added.
    assert cc().findings == []
    # Notices that state the total due (call + fee, 106,250) also pass.
    assert cc(total_called_amount=10_625_000).findings == []
    # Anything else, such as the fee counted twice, is a mismatch.
    [f] = cc(total_called_amount=11_250_000).findings
    assert f.code == "call_total_mismatch" and "106,250.00 with fees" in f.message


def test_other_items_are_excluded_and_multiple_call_lines_are_summed():
    ext = clean("capital_call")
    ext["line_items"] = [line_item("capital_call", 6_000_000), line_item("capital_call", 4_000_000),
                         line_item("other", 1_000)]
    assert run("capital_call", ext).findings == []


def test_12_no_call_line_items_warns_and_skips_the_total_check():
    ext = clean("capital_call")
    ext["line_items"] = [line_item("fee", 625_000)]
    set_field(ext, "total_called_amount", 1)  # would mismatch if checked
    report = run("capital_call", ext)
    assert codes(report) == ["no_call_line_items"]
    assert report.findings[0].severity is Severity.WARNING


def test_13_total_above_commitment_warns():
    ext = clean("capital_call")
    set_field(ext, "commitment_amount", 9_000_000)
    [f] = run("capital_call", ext).findings
    assert (f.code, f.severity) == ("commitment_exceeded", Severity.WARNING)


def test_14_zero_total_warns():
    ext = clean("capital_call")
    set_field(ext, "total_called_amount", 0)
    ext["line_items"][0]["amount_cents"] = 0
    [f] = run("capital_call", ext).findings
    assert (f.code, f.severity) == ("zero_call", Severity.WARNING)
