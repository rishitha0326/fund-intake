"""flatten_for_storage: money to cents, dates to date objects, no guessing."""
from datetime import date

import pytest

from extraction_schemas import CapitalCallExtraction, DistributionExtraction
from fakes import extraction_input
from fixtures import GOLDEN_FIXTURES
from parse_extraction import flatten_for_storage


def _cc():
    _, expected = GOLDEN_FIXTURES["capital_call_granite"]()
    return CapitalCallExtraction.model_validate(extraction_input(expected))


def test_flatten_capital_call():
    flat = flatten_for_storage(_cc())
    assert flat["total_called_amount_cents"] == 10625000
    assert flat["commitment_amount_cents"] == 100000000
    assert flat["due_date"] == date(2026, 12, 1)
    assert flat["investor_name"] == "Alder Family Trust"
    assert flat["round_number"] == 4
    assert [(i["item_type"], i["amount_cents"]) for i in flat["line_items"]] == [
        ("capital_call", 10000000), ("fee", 625000)]


def test_negative_amount_kept_negative():
    _, expected = GOLDEN_FIXTURES["distribution_granite"]()
    data = extraction_input(expected)
    data["line_items"][2]["amount"]["value"] = "-1250.00"  # validation reports it; parsing keeps the sign
    flat = flatten_for_storage(DistributionExtraction.model_validate(data))
    assert flat["line_items"][2]["amount_cents"] == -125000


def test_null_money_stays_none():
    cc = _cc()
    cc.commitment_amount.value = None
    assert flatten_for_storage(cc)["commitment_amount_cents"] is None


def test_unparseable_money_names_the_field():
    cc = _cc()
    # bypass validation the way a bad stored value would arrive
    object.__setattr__(cc.total_called_amount, "value", "1.005")
    with pytest.raises(ValueError, match="total_called_amount"):
        flatten_for_storage(cc)
