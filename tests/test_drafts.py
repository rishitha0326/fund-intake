"""Part 8 draft mapping as pure functions (tests 15-17 and the mapping rules)."""
from datetime import date

from drafts import ROC_SOURCE_FIELD, build_drafts
from parse_extraction import flatten_for_validation


def f(value, confidence=0.95, page=1):
    return {"value": value, "confidence": confidence if value is not None else 0.0,
            "page": page if value is not None else None, "quote": None if value is None else str(value)}


def item(item_type, amount, description="x"):
    return {"item_type": item_type, "description": description, "amount": f(amount), "page": 1}


def distribution(gross="1000.00", roc="0.00", items=()):
    return flatten_for_validation({
        "fund_name": f("Fund"), "investor_name": f("Inv"), "account_number": f(None),
        "notice_date": f("2026-10-01"), "payment_date": f("2026-10-05"), "round_number": f(1),
        "gross_distribution_amount": f(gross), "return_of_capital_amount": f(roc),
        "net_distribution_amount": f(gross), "currency": f("USD"), "line_items": list(items),
    })


def capital_call(total, items=(), notice="2026-11-01", total_conf=0.95):
    return flatten_for_validation({
        "fund_name": f("Fund"), "investor_name": f("Inv"), "account_number": f(None),
        "notice_date": f(notice), "due_date": f("2026-11-20"), "round_number": f(2),
        "commitment_amount": f("1000000.00"), "total_called_amount": f(total, total_conf),
        "currency": f("USD"), "line_items": list(items),
    })


def test_15_distribution_without_fees_or_roc_is_one_transaction():
    out = build_drafts("distribution", distribution(roc="0.00",
                       items=[item("distribution", "1000.00")]), holding_id=3, round_id=7)
    [t] = out.transactions
    assert (t["type"], t["amount_cents"], t["effective_date"]) == ("distribution", 100_000, date(2026, 10, 5))
    assert (t["holding_id"], t["round_id"], t["status"]) == (3, 7, "draft")
    assert out.statements == [] and out.skipped == []
    assert out.not_imported == [("line_items[0]", "distribution", "x")]


def test_16_statement_is_one_row_and_no_transactions_whatever_the_line_items():
    raw = {
        "fund_name": f("Fund"), "investor_name": f("Inv"), "account_number": f(None),
        "as_of_date": f("2026-09-30"), "commitment_amount": f("1000.00"),
        "ending_capital_amount": f("450.10"), "contributions_to_date": f("400.00"),
        "distributions_to_date": f(None), "currency": f("USD"),
        "line_items": [item("fee", "5.00"), item("distribution", "10.00")],  # ignored
    }
    out = build_drafts("capital_account_statement", flatten_for_validation(raw), holding_id=None, round_id=9)
    assert out.transactions == []
    assert out.statements == [{
        "holding_id": None, "as_of_date": date(2026, 9, 30), "ending_capital_cents": 45_010,
        "contributions_to_date_cents": 40_000, "distributions_to_date_cents": None, "status": "draft",
    }]


def test_17_amounts_are_exact_integer_cents():
    out = build_drafts("distribution", distribution(gross="1234.56", roc="0.10",
                       items=[item("fee", "0.29")]))
    amounts = {t["type"]: t["amount_cents"] for t in out.transactions}
    assert amounts == {"distribution": 123456, "fee": 29, "return_of_capital": 10}
    assert all(type(a) is int for a in amounts.values())


def test_return_of_capital_is_marked_as_part_of_gross():
    out = build_drafts("distribution", distribution(gross="500.00", roc="200.00",
                       items=[item("return_of_capital", "200.00"), item("distribution", "300.00")]))
    rows = {t["type"]: t for t in out.transactions}
    assert set(rows) == {"distribution", "return_of_capital"}  # the ROC line item is not a second row
    assert rows["return_of_capital"]["source_field"] == ROC_SOURCE_FIELD
    # Money distributed counts only distribution rows: the ROC is inside the gross.
    assert sum(t["amount_cents"] for t in out.transactions if t["type"] == "distribution") == 50_000


def test_capital_call_other_items_are_not_imported_and_roc_is():
    out = build_drafts("capital_call", capital_call("1000.00", items=[
        item("capital_call", "1000.00"), item("other", "12.00", "Wire fee waived"),
        item("return_of_capital", "50.00")]))
    assert sorted(t["type"] for t in out.transactions) == ["capital_call", "return_of_capital"]
    assert out.not_imported == [("line_items[0]", "capital_call", "x"), ("line_items[1]", "other", "Wire fee waived")]


def test_capital_call_total_that_matches_neither_convention_is_kept_as_stated():
    # Validation raises call_total_mismatch; the draft keeps the stated total for the reviewer.
    out = build_drafts("capital_call", capital_call("999.00", items=[
        item("capital_call", "1000.00"), item("fee", "10.00")]))
    rows = {t["type"]: t for t in out.transactions}
    assert rows["capital_call"]["amount_cents"] == 99_900
    assert rows["capital_call"]["source_field"] == "total_called_amount"


def test_confidence_is_the_minimum_of_the_fields_used():
    out = build_drafts("capital_call", capital_call("1060.00", total_conf=0.9, items=[
        item("capital_call", "1000.00"), {**item("fee", "60.00"), "amount": f("60.00", 0.8)}]))
    rows = {t["type"]: t for t in out.transactions}
    assert rows["capital_call"]["confidence"] == 0.8  # total less fees uses the fee amount too
    assert rows["fee"]["confidence"] == 0.8


def test_missing_date_skips_the_row_and_says_why():
    out = build_drafts("capital_call", capital_call("1000.00", notice=None))
    assert out.transactions == []
    assert out.skipped == ["capital_call from total_called_amount: effective date is missing or unreadable"]
