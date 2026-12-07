"""Shared checks for every document type, plus helpers the type modules use."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Iterator

from extraction_schemas import DateField, MoneyField, SCHEMAS
from money import from_cents
from validation import Finding, RuleConfig, Severity

E, W = Severity.ERROR, Severity.WARNING

CODES = {
    "missing_required_field": E,
    "low_confidence_field": W,
    "invalid_currency": E,
    "negative_amount": E,
    "amount_precision": E,
    "future_date": E,
    "unparseable_date": E,
    "page_out_of_range": W,
}

ALWAYS_REQUIRED = ("fund_name", "investor_name", "account_number", "currency")
# Due and payment dates are normally in the future when a notice arrives, so
# only the document's own date is checked against today.
FUTURE_DATE_FIELDS = ("notice_date", "as_of_date")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
CURRENCY = re.compile(r"[A-Z]{3}")


# ---- Field helpers -------------------------------------------------------------

def money_fields(doc_type: str) -> list[str]:
    model = SCHEMAS[doc_type]
    return [n for n, f in model.model_fields.items() if f.annotation is MoneyField]


def date_fields(doc_type: str) -> list[str]:
    model = SCHEMAS[doc_type]
    return [n for n, f in model.model_fields.items() if f.annotation is DateField]


def required_fields(doc_type: str) -> list[str]:
    return [*ALWAYS_REQUIRED, *date_fields(doc_type), *money_fields(doc_type)]


def raw_value(extraction: dict, name: str, doc_type: str) -> Any:
    """The stored value of an extraction field (money fields live under *_cents)."""
    key = f"{name}_cents" if name in money_fields(doc_type) else name
    return extraction.get(key)


def cents(extraction: dict, name: str) -> int | None:
    """A money field as int cents, or None when it is missing or not whole cents."""
    v = extraction.get(f"{name}_cents")
    return v if is_cents(v) else None


def is_cents(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def as_date(v: Any) -> date | None:
    """A date object, or an ISO YYYY-MM-DD string parsed strictly; None otherwise."""
    if isinstance(v, date):
        return v
    if isinstance(v, str) and ISO_DATE.fullmatch(v):
        try:
            return date.fromisoformat(v)
        except ValueError:
            return None
    return None


def date_of(extraction: dict, name: str) -> date | None:
    return as_date(extraction.get(name))


def line_items(extraction: dict, item_type: str | None = None) -> list[tuple[int, dict]]:
    items = extraction.get("line_items") or []
    return [(i, li) for i, li in enumerate(items) if item_type is None or li.get("item_type") == item_type]


def sum_cents(items: list[tuple[int, dict]]) -> int | None:
    """Sum of line item amounts, or None if any amount is missing or not whole cents."""
    amounts = [li.get("amount_cents") for _, li in items]
    if not all(is_cents(a) for a in amounts):
        return None
    return sum(amounts)


def fmt(c: int) -> str:
    return f"{from_cents(c):,}"


def _numeric(v: Any) -> Decimal | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, Decimal)):
        return Decimal(v)
    if isinstance(v, (float, str)):
        try:
            d = Decimal(str(v).strip())
        except InvalidOperation:
            return None
        return d if d.is_finite() else None
    return None


def _money_values(extraction: dict, doc_type: str) -> Iterator[tuple[str, Any]]:
    """(field label, cents value) for every money field and line item amount that has a value."""
    for name in money_fields(doc_type):
        v = extraction.get(f"{name}_cents")
        if v is not None:
            yield name, v
    for i, li in line_items(extraction):
        # A negative "other" item is a deduction such as withholding: the prompt records
        # it with its sign, and the distribution net check subtracts it.
        if li.get("amount_cents") is not None and not (
                li.get("item_type") == "other" and is_cents(li["amount_cents"]) and li["amount_cents"] < 0):
            yield f"line_items[{i}].amount", li["amount_cents"]


def _meta(extraction: dict) -> dict:
    return extraction.get("field_meta") or {}


# ---- Checks ----------------------------------------------------------------------

def missing_required_field(extraction: dict, config: RuleConfig) -> list[Finding]:
    return [
        Finding("missing_required_field", E, name, f"{name} is required but was not found in the document.")
        for name in required_fields(config.doc_type)
        if raw_value(extraction, name, config.doc_type) is None
    ]


def low_confidence_field(extraction: dict, config: RuleConfig) -> list[Finding]:
    threshold = config.field_confidence_threshold
    out = []
    for name, meta in _meta(extraction).items():
        if raw_value(extraction, name, config.doc_type) is None:
            continue  # missing values are missing_required_field's job
        conf = meta.get("confidence")
        if conf is not None and conf < threshold:
            out.append(Finding("low_confidence_field", W, name,
                               f"{name} was extracted with confidence {conf:.2f}, below {threshold:.2f}."))
    for i, li in line_items(extraction):
        conf = li.get("confidence")
        if li.get("amount_cents") is not None and conf is not None and conf < threshold:
            out.append(Finding("low_confidence_field", W, f"line_items[{i}].amount",
                               f"line_items[{i}].amount was extracted with confidence {conf:.2f}, "
                               f"below {threshold:.2f}."))
    return out


def invalid_currency(extraction: dict, config: RuleConfig) -> list[Finding]:
    cur = extraction.get("currency")
    if cur is None or (isinstance(cur, str) and CURRENCY.fullmatch(cur)):
        return []
    return [Finding("invalid_currency", E, "currency",
                    f"currency {cur!r} is not a three-letter uppercase ISO 4217 code.")]


def negative_amount(extraction: dict, config: RuleConfig) -> list[Finding]:
    out = []
    for label, v in _money_values(extraction, config.doc_type):
        n = _numeric(v)
        if n is not None and n < 0:
            shown = fmt(v) if is_cents(v) else str(n / 100)
            out.append(Finding("negative_amount", E, label,
                               f"{label} is negative ({shown}); amounts, fees and return of capital "
                               "are stored as positive numbers."))
    return out


def amount_precision(extraction: dict, config: RuleConfig) -> list[Finding]:
    out = []
    for label, v in _money_values(extraction, config.doc_type):
        if is_cents(v):
            continue
        n = _numeric(v)
        detail = f"{n / 100} has more than 2 decimal places" if n is not None else f"{v!r} is not a valid amount"
        out.append(Finding("amount_precision", E, label, f"{label}: {detail}."))
    return out


def future_date(extraction: dict, config: RuleConfig) -> list[Finding]:
    out = []
    for name in date_fields(config.doc_type):
        if name not in FUTURE_DATE_FIELDS:
            continue
        d = date_of(extraction, name)
        if d is not None and d > config.today:
            out.append(Finding("future_date", E, name,
                               f"{name} {d.isoformat()} is after today ({config.today.isoformat()})."))
    return out


def unparseable_date(extraction: dict, config: RuleConfig) -> list[Finding]:
    out = []
    for name in date_fields(config.doc_type):
        v = extraction.get(name)
        if v is not None and as_date(v) is None:
            out.append(Finding("unparseable_date", E, name, f"{name} {v!r} is not an ISO date (YYYY-MM-DD)."))
    return out


def page_out_of_range(extraction: dict, config: RuleConfig) -> list[Finding]:
    if config.page_count is None:
        return []
    pages = [(name, meta.get("page")) for name, meta in _meta(extraction).items()]
    pages += [(f"line_items[{i}]", li.get("page")) for i, li in line_items(extraction)]
    return [
        Finding("page_out_of_range", W, name,
                f"{name} cites page {page}, but the document has {config.page_count} page(s).")
        for name, page in pages
        if page is not None and not (1 <= page <= config.page_count)
    ]


CHECKS = (
    missing_required_field,
    low_confidence_field,
    invalid_currency,
    negative_amount,
    amount_precision,
    future_date,
    unparseable_date,
    page_out_of_range,
)


def run(extraction: dict, config: RuleConfig) -> list[Finding]:
    findings: list[Finding] = []
    for check in CHECKS:
        findings.extend(check(extraction, config))
    return findings
