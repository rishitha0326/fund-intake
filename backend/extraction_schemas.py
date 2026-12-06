"""Pydantic schemas for structured extraction (Part 5).

The model returns strings for money and dates; nothing here does arithmetic.
parse_extraction.flatten_for_storage converts money to integer cents and dates
to date objects. Validation is strict: an amount with three decimals, a date
that is not YYYY-MM-DD, an unknown line item type or a missing key all fail,
and the extractor retries once with the error text before giving up.
"""
import copy
from datetime import date
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, model_validator
from pydantic import Field as PydanticField

MAX_QUOTE_CHARS = 200

# Plain decimal string, optional leading minus, at most 2 decimal places.
# No commas, no currency symbols, no parentheses.
MONEY_PATTERN = r"^-?\d+(\.\d{1,2})?$"
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
CURRENCY_PATTERN = r"^[A-Z]{3}$"


def _real_date(value: str) -> str:
    date.fromisoformat(value)  # rejects 2026-02-30 and similar
    return value


Money = Annotated[
    str,
    StringConstraints(pattern=MONEY_PATTERN),
    PydanticField(description='Amount as written, without commas or currency symbols, at most 2 decimals, e.g. "12500.00".'),
]
IsoDate = Annotated[
    str,
    StringConstraints(pattern=DATE_PATTERN),
    AfterValidator(_real_date),
    PydanticField(description="ISO date YYYY-MM-DD.", json_schema_extra={"format": "date"}),
]
Currency = Annotated[
    str,
    StringConstraints(pattern=CURRENCY_PATTERN),
    PydanticField(description='ISO 4217 code, e.g. "USD".'),
]

T = TypeVar("T")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Field(_Strict, Generic[T]):
    """One extracted value with its evidence."""

    value: T | None = PydanticField(description="The value as stated in the document, or null if not present.")
    confidence: float = PydanticField(ge=0, le=1, description="0 to 1. Use 0 when value is null.")
    page: int | None = PydanticField(ge=1, description="1-based page where the value was found, or null.")
    quote: str | None = PydanticField(
        max_length=MAX_QUOTE_CHARS,
        description=f"Short exact text the value came from (at most {MAX_QUOTE_CHARS} characters), or null.",
    )

    @model_validator(mode="after")
    def _null_means_zero_confidence(self):
        # The prompt asks for confidence 0 on a missing value. Code enforces it
        # instead of failing the whole extraction over it.
        if self.value is None:
            self.confidence = 0.0
        return self


# Concrete subclasses give the JSON schema readable $defs names.
class TextField(Field[str]):
    pass


class MoneyField(Field[Money]):
    pass


class DateField(Field[IsoDate]):
    pass


class IntField(Field[int]):
    pass


class CurrencyField(Field[Currency]):
    pass


ItemType = Literal["capital_call", "distribution", "fee", "return_of_capital", "other"]


class LineItem(_Strict):
    item_type: ItemType = PydanticField(
        description='Use "fee" for fees, "return_of_capital" for return of capital, '
        '"capital_call" / "distribution" for the called or distributed amount, "other" for anything else.'
    )
    description: str = PydanticField(description="The line's label exactly as written in the document.")
    amount: MoneyField
    page: int | None = PydanticField(ge=1, description="1-based page of the line, or null.")


class _Common(_Strict):
    fund_name: TextField
    investor_name: TextField
    account_number: TextField


class CapitalCallExtraction(_Common):
    notice_date: DateField
    due_date: DateField
    round_number: IntField
    commitment_amount: MoneyField
    total_called_amount: MoneyField
    currency: CurrencyField
    line_items: list[LineItem]


class DistributionExtraction(_Common):
    notice_date: DateField
    payment_date: DateField
    round_number: IntField
    gross_distribution_amount: MoneyField
    return_of_capital_amount: MoneyField
    net_distribution_amount: MoneyField
    currency: CurrencyField
    line_items: list[LineItem]


class CapitalAccountStatementExtraction(_Common):
    as_of_date: DateField
    commitment_amount: MoneyField
    ending_capital_amount: MoneyField
    contributions_to_date: MoneyField
    distributions_to_date: MoneyField
    currency: CurrencyField


Extraction = CapitalCallExtraction | DistributionExtraction | CapitalAccountStatementExtraction

SCHEMAS: dict[str, type[_Strict]] = {
    "capital_call": CapitalCallExtraction,
    "distribution": DistributionExtraction,
    "capital_account_statement": CapitalAccountStatementExtraction,
}

# Field names by kind, for parsing and scoring.
MONEY_FIELDS = {
    name for model in SCHEMAS.values() for name, f in model.model_fields.items()
    if f.annotation is MoneyField
}
DATE_FIELDS = {
    name for model in SCHEMAS.values() for name, f in model.model_fields.items()
    if f.annotation is DateField
}

# Keywords the API's strict tool mode does not accept. Pydantic still enforces
# them on the parsed result; the descriptions tell the model the format.
_UNSUPPORTED_KEYWORDS = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                         "multipleOf", "minLength", "maxLength", "pattern", "title"}


def _strip(node):
    if isinstance(node, dict):
        return {
            k: _strip(v) for k, v in node.items()
            # "title" is only dropped as a schema keyword, never as a property name.
            if not (k in _UNSUPPORTED_KEYWORDS and not isinstance(v, dict))
        }
    if isinstance(node, list):
        return [_strip(v) for v in node]
    return node


def tool_input_schema(doc_type: str) -> dict:
    """JSON schema for the record_extraction tool, generated from the Pydantic model."""
    schema = SCHEMAS[doc_type].model_json_schema()
    return _strip(copy.deepcopy(schema))
