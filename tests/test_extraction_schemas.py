"""Pydantic extraction schemas: strict money, dates, required keys and item types."""
import copy
import json

import pytest
from pydantic import ValidationError

from extraction_schemas import (
    CapitalAccountStatementExtraction,
    CapitalCallExtraction,
    DistributionExtraction,
    tool_input_schema,
)
from fakes import extraction_input
from fixtures import GOLDEN_FIXTURES


@pytest.fixture
def cc_input():
    _, expected = GOLDEN_FIXTURES["capital_call_granite"]()
    return extraction_input(expected)


def test_valid_capital_call_parses(cc_input):
    cc = CapitalCallExtraction.model_validate(cc_input)
    assert cc.fund_name.value == "Granite Peak Capital Partners III, L.P."
    assert cc.total_called_amount.value == "106250.00"
    assert cc.round_number.value == 4
    assert [i.item_type for i in cc.line_items] == ["capital_call", "fee"]


def test_valid_distribution_and_statement_parse():
    for name, model in (("distribution_granite", DistributionExtraction),
                        ("statement_granite", CapitalAccountStatementExtraction)):
        _, expected = GOLDEN_FIXTURES[name]()
        model.model_validate(extraction_input(expected))


@pytest.mark.parametrize("bad", ["12500.005", "12,500.00", "$12500.00", "12500.0.0", "abc"])
def test_bad_money_string_fails(cc_input, bad):
    cc_input["total_called_amount"]["value"] = bad
    with pytest.raises(ValidationError):
        CapitalCallExtraction.model_validate(cc_input)


def test_money_number_instead_of_string_fails(cc_input):
    cc_input["total_called_amount"]["value"] = 106250.0
    with pytest.raises(ValidationError):
        CapitalCallExtraction.model_validate(cc_input)


@pytest.mark.parametrize("bad", ["12/01/2026", "2026-12-1", "December 1, 2026", "2026-02-30"])
def test_wrong_date_format_fails(cc_input, bad):
    cc_input["due_date"]["value"] = bad
    with pytest.raises(ValidationError):
        CapitalCallExtraction.model_validate(cc_input)


def test_missing_required_field_fails(cc_input):
    del cc_input["investor_name"]
    with pytest.raises(ValidationError):
        CapitalCallExtraction.model_validate(cc_input)


def test_unknown_item_type_fails(cc_input):
    cc_input["line_items"][0]["item_type"] = "carried_interest"
    with pytest.raises(ValidationError):
        CapitalCallExtraction.model_validate(cc_input)


def test_extra_key_fails(cc_input):
    cc_input["notes"] = "extra"
    with pytest.raises(ValidationError):
        CapitalCallExtraction.model_validate(cc_input)


def test_quote_longer_than_200_fails(cc_input):
    cc_input["fund_name"]["quote"] = "x" * 201
    with pytest.raises(ValidationError):
        CapitalCallExtraction.model_validate(cc_input)


def test_null_value_forces_zero_confidence(cc_input):
    cc_input["account_number"] = {"value": None, "confidence": 0.7, "page": None, "quote": None}
    cc = CapitalCallExtraction.model_validate(cc_input)
    assert cc.account_number.value is None and cc.account_number.confidence == 0.0


def test_tool_schema_is_strict_compatible():
    for doc_type in ("capital_call", "distribution", "capital_account_statement"):
        schema = tool_input_schema(doc_type)
        text = json.dumps(schema)
        for keyword in ('"pattern"', '"maxLength"', '"minimum"', '"maximum"', '"title"'):
            assert keyword not in text
        # every object forbids extra keys and requires all its properties
        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "object" and "properties" in node:
                    assert node.get("additionalProperties") is False
                    assert set(node["required"]) == set(node["properties"])
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(copy.deepcopy(schema))
