"""Builders for Part 6 validation tests.

Extractions are plain dicts in the flatten_for_storage shape (money as *_cents
ints, dates as date objects, line_items with amount_cents/page/confidence) plus
field_meta, as parse_extraction.flatten_for_validation produces. Each builder
returns a "clean" extraction that passes every rule; a test changes one thing.
"""
import copy
from datetime import date
from types import SimpleNamespace

from validation import validate_extraction

TODAY = date(2026, 12, 6)
PAGE_COUNT = 2
CONFIG = SimpleNamespace(FIELD_CONFIDENCE_THRESHOLD=0.85, TODAY_OVERRIDE=None)

_MONEY_SUFFIX = "_cents"


def line_item(item_type: str, amount_cents, page=1, confidence=0.99, description=None) -> dict:
    return {
        "item_type": item_type,
        "description": description or item_type.replace("_", " ").title(),
        "amount_cents": amount_cents,
        "page": page,
        "confidence": confidence,
        "quote": None,
    }


def _build(values: dict, items: list[dict] | None) -> dict:
    ext = dict(values)
    if items is not None:
        ext["line_items"] = items
    ext["field_meta"] = {
        name.removesuffix(_MONEY_SUFFIX): {"confidence": 0.99, "page": 1} for name in values
    }
    return ext


def _common() -> dict:
    return {
        "fund_name": "Granite Peak Capital Partners III, L.P.",
        "investor_name": "Alder Family Trust",
        "account_number": "ACC-1001",
        "currency": "USD",
    }


def clean_capital_call() -> dict:
    return _build(
        _common() | {
            "notice_date": date(2026, 11, 14),
            "due_date": date(2026, 12, 1),
            "round_number": 4,
            "commitment_amount_cents": 100_000_000,  # 1,000,000.00
            "total_called_amount_cents": 10_000_000,  # 100,000.00
        },
        [line_item("capital_call", 10_000_000), line_item("fee", 625_000)],
    )


def clean_distribution() -> dict:
    return _build(
        _common() | {
            "notice_date": date(2026, 10, 23),
            "payment_date": date(2026, 10, 30),
            "round_number": 2,
            "gross_distribution_amount_cents": 100_000,  # 1,000.00
            "return_of_capital_amount_cents": 40_000,  # 400.00
            "net_distribution_amount_cents": 97_500,  # 975.00
        },
        [line_item("return_of_capital", 40_000), line_item("distribution", 60_000), line_item("fee", 2_500)],
    )


def clean_statement() -> dict:
    return _build(
        _common() | {
            "as_of_date": date(2026, 9, 30),
            "commitment_amount_cents": 100_000_000,
            "ending_capital_amount_cents": 45_000_000,
            "contributions_to_date_cents": 40_000_000,
            "distributions_to_date_cents": 13_500_000,
        },
        None,
    )


CLEAN = {
    "capital_call": clean_capital_call,
    "distribution": clean_distribution,
    "capital_account_statement": clean_statement,
}


def clean(doc_type: str) -> dict:
    return copy.deepcopy(CLEAN[doc_type]())


def set_field(ext: dict, name: str, value=..., confidence=None, page=...) -> dict:
    """Change one field: value (by extraction name, money goes to *_cents), confidence, page."""
    key = f"{name}{_MONEY_SUFFIX}" if f"{name}{_MONEY_SUFFIX}" in ext else name
    if value is not ...:
        ext[key] = value
    meta = ext["field_meta"].setdefault(name, {"confidence": 0.99, "page": 1})
    if confidence is not None:
        meta["confidence"] = confidence
    if page is not ...:
        meta["page"] = page
    return ext


def run(doc_type: str, ext: dict, page_count: int = PAGE_COUNT, today: date = TODAY):
    return validate_extraction(doc_type, ext, page_count, CONFIG, today)


def codes(report) -> list[str]:
    return [f.code for f in report.findings]


def by_code(report, code: str) -> list:
    return [f for f in report.findings if f.code == code]
