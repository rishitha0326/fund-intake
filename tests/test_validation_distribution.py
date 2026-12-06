"""Part 6 distribution rules (tests 15-20)."""
from datetime import date

from validation import Severity
from validation_cases import by_code, clean, codes, line_item, run, set_field


def dist(gross, net, fees=(), roc=0, roc_items=None):
    ext = clean("distribution")
    set_field(ext, "gross_distribution_amount", gross)
    set_field(ext, "net_distribution_amount", net)
    set_field(ext, "return_of_capital_amount", roc)
    items = [line_item("fee", f) for f in fees]
    items += [line_item("return_of_capital", r) for r in (roc_items or [])]
    ext["line_items"] = items
    return run("distribution", ext)


def test_15_net_equals_gross_minus_fee():
    assert dist(100_000, 97_500, fees=[2_500]).findings == []


def test_16_net_ignoring_the_fee_is_a_mismatch():
    [f] = dist(100_000, 100_000, fees=[2_500]).findings
    assert (f.code, f.severity, f.field) == ("net_mismatch", Severity.ERROR, "net_distribution_amount")


def test_17_without_fees_net_must_equal_gross():
    assert dist(100_000, 100_000).findings == []
    assert codes(dist(100_000, 99_900)) == ["net_mismatch"]


def test_several_fee_lines_are_summed():
    assert dist(100_000, 96_000, fees=[2_500, 1_500]).findings == []


def test_18_return_of_capital_above_gross():
    [f] = by_code(dist(100_000, 100_000, roc=100_001), "return_of_capital_exceeds_gross")
    assert (f.severity, f.field) == (Severity.ERROR, "return_of_capital_amount")


def test_19_return_of_capital_lines_must_sum_to_the_amount():
    report = dist(100_000, 100_000, roc=40_000, roc_items=[30_000, 5_000])
    [f] = report.findings
    assert (f.code, f.severity) == ("return_of_capital_mismatch", Severity.WARNING)
    assert dist(100_000, 100_000, roc=40_000, roc_items=[30_000, 10_000]).findings == []
    assert dist(100_000, 100_000, roc=40_000).findings == []  # no such lines, no check


def test_20_payment_before_notice():
    ext = set_field(clean("distribution"), "payment_date", date(2026, 10, 22))
    [f] = run("distribution", ext).findings
    assert (f.code, f.severity, f.field) == ("payment_before_notice", Severity.ERROR, "payment_date")
