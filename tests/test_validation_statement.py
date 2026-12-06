"""Part 6 capital account statement rules (tests 21-22)."""
from validation import Severity
from validation_cases import clean, run, set_field


def test_21_contributions_above_commitment_warns():
    ext = set_field(clean("capital_account_statement"), "contributions_to_date", 100_000_001)
    [f] = run("capital_account_statement", ext).findings
    assert (f.code, f.severity) == ("contributions_exceed_commitment", Severity.WARNING)


def test_22_distributions_above_contributions_is_only_a_warning():
    ext = set_field(clean("capital_account_statement"), "distributions_to_date", 40_000_001)
    report = run("capital_account_statement", ext)
    [f] = report.findings
    assert (f.code, f.severity, f.field) == (
        "distributions_exceed_contributions", Severity.WARNING, "distributions_to_date")
    assert report.has_errors is False and report.needs_review is True
