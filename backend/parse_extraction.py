"""Convert a validated extraction into storage values: integer cents and dates.

No guessing: a money string that does not parse exactly raises ValueError naming
the field. Totals are not checked here (Part 6).
"""
from datetime import date

from extraction_schemas import DATE_FIELDS, MONEY_FIELDS, Extraction
from money import to_cents as _money_to_cents


def to_cents(money_str: str) -> int:
    """money.to_cents, restricted to strings. Refuses more than 2 decimal places."""
    if not isinstance(money_str, str):
        raise ValueError(f"amount must be a string, got {type(money_str).__name__}")
    return _money_to_cents(money_str)


def _cents(field_name: str, value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return to_cents(value)
    except (ValueError, TypeError) as e:
        raise ValueError(f"{field_name}: {e}") from None


def _date(field_name: str, value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"{field_name}: {e}") from None


def flatten_for_storage(extraction: Extraction) -> dict:
    """{field: value} with money as *_cents ints, dates as date objects, other
    values as-is, and line_items as a list of dicts with amount_cents."""
    out: dict = {}
    for name in type(extraction).model_fields:
        if name == "line_items":
            continue
        value = getattr(extraction, name).value
        if name in MONEY_FIELDS:
            out[f"{name}_cents"] = _cents(name, value)
        elif name in DATE_FIELDS:
            out[name] = _date(name, value)
        else:
            out[name] = value
    if hasattr(extraction, "line_items"):
        out["line_items"] = [
            {
                "item_type": item.item_type,
                "description": item.description,
                "amount_cents": _cents(f"line_items[{i}].amount", item.amount.value),
                "page": item.page if item.page is not None else item.amount.page,
                "confidence": item.amount.confidence,
                "quote": item.amount.quote,
            }
            for i, item in enumerate(extraction.line_items)
        ]
    return out
