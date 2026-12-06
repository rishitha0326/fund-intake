"""Convert a validated extraction into storage values: integer cents and dates.

No guessing: a money string that does not parse exactly raises ValueError naming
the field. Totals are checked by validation.py (Part 6), which reads
flatten_for_validation.
"""
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from extraction_schemas import DATE_FIELDS, MONEY_FIELDS, Extraction
from money import to_cents as _money_to_cents

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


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


# ---- Validation input (Part 6) ---------------------------------------------------

def _lenient_cents(value):
    """int cents when exact; otherwise keep enough for validation to report it:
    a Decimal of fractional cents for too many decimals, or the raw value."""
    if value is None:
        return None
    try:
        return to_cents(value)
    except (ValueError, TypeError):
        pass
    try:
        return Decimal(str(value).strip()) * 100
    except InvalidOperation:
        return value


def _lenient_date(value):
    if isinstance(value, str) and _ISO_DATE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return value  # None, or a string validation reports as unparseable_date


def flatten_for_validation(raw: dict) -> dict:
    """The flatten_for_storage shape built from stored extraction JSON, plus
    field_meta ({name: {"confidence", "page", "quote"}}). Never raises for bad values:
    they are kept so the validator can report them."""
    out: dict = {}
    meta: dict = {}
    for name, f in raw.items():
        if name == "line_items":
            continue
        f = f or {}
        value = f.get("value")
        meta[name] = {"confidence": f.get("confidence"), "page": f.get("page"), "quote": f.get("quote")}
        if name in MONEY_FIELDS:
            out[f"{name}_cents"] = _lenient_cents(value)
        elif name in DATE_FIELDS:
            out[name] = _lenient_date(value)
        else:
            out[name] = value
    if "line_items" in raw:
        items = []
        for item in raw["line_items"] or []:
            amount = item.get("amount") or {}
            page = item.get("page")
            items.append({
                "item_type": item.get("item_type"),
                "description": item.get("description"),
                "amount_cents": _lenient_cents(amount.get("value")),
                "page": page if page is not None else amount.get("page"),
                "confidence": amount.get("confidence"),
                "quote": amount.get("quote"),
            })
        out["line_items"] = items
    out["field_meta"] = meta
    return out
