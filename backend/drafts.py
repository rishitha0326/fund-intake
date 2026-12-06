"""Draft transactions and statements from a flattened extraction (Part 8).

Pure functions: no database, no model calls. Input is
parse_extraction.flatten_for_validation(stored_json) (cents, dates, line_items,
field_meta). Every row is status "draft"; posting is Part 9. A row's confidence
is the minimum confidence of the fields it was built from.

Mapping (also in CLAUDE.md, "Pipeline"):

capital_call
  capital_call  total_called_amount on notice_date. Notices state either the
                called amount or the total due (called amount plus fees); Part 6
                accepts both. When total_called_amount equals the capital_call
                line items plus the fee line items, the fees are subtracted so
                the separate fee rows are not counted twice (source_field
                "total_called_amount (less fees)").
  fee           one per fee line item, on notice_date.
  return_of_capital  one per return_of_capital line item (rare on calls).
  capital_call and other line items are not rows.

distribution
  distribution  gross_distribution_amount on payment_date.
  fee           one per fee line item, on payment_date.
  return_of_capital  return_of_capital_amount when > 0. It is part of the gross
                amount, so totals of money distributed must count only the
                distribution rows (source_field says "included in gross").
  return_of_capital, distribution and other line items are not rows.

capital_account_statement
  no transactions; one statement row.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

ROC_SOURCE_FIELD = "return_of_capital_amount (included in gross)"
FEE_INCLUSIVE_SOURCE_FIELD = "total_called_amount (less fees)"

# Line items that become their own rows, by document type. The rest stay in
# extraction_json and show as "not imported" in review.
_ITEM_ROWS = {
    "capital_call": ("fee", "return_of_capital"),
    "distribution": ("fee",),
    "capital_account_statement": (),
}


@dataclass
class DraftSet:
    transactions: list[dict] = field(default_factory=list)
    statements: list[dict] = field(default_factory=list)
    # Rows that could not be built (amount or date missing or unreadable).
    # Validation reports the bad field; the pipeline adds a draft_not_created alert.
    skipped: list[str] = field(default_factory=list)
    # Line items kept only in extraction_json: (source_field, item_type, description).
    not_imported: list[tuple[str, str, str | None]] = field(default_factory=list)


def _meta(extraction: dict, name: str) -> dict:
    return (extraction.get("field_meta") or {}).get(name) or {}


def _min_conf(*values) -> float | None:
    known = [v for v in values if isinstance(v, (int, float))]
    return min(known) if known else None


def _is_cents(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _items(extraction: dict) -> list[tuple[int, dict]]:
    return list(enumerate(extraction.get("line_items") or []))


def _sum(items: list[tuple[int, dict]]) -> int | None:
    """Sum of item amounts, or None if any is not exact cents."""
    amounts = [i["amount_cents"] for _, i in items]
    return sum(amounts) if all(_is_cents(a) for a in amounts) else None


class _Builder:
    def __init__(self, extraction: dict, holding_id: int | None, round_id: int | None):
        self.x = extraction
        self.holding_id = holding_id
        self.round_id = round_id
        self.out = DraftSet()

    def txn(self, type_, amount, effective_date, source_field, confidence, page, quote):
        if not _is_cents(amount) or not isinstance(effective_date, date):
            what = "amount" if not _is_cents(amount) else "effective date"
            self.out.skipped.append(f"{type_} from {source_field}: {what} is missing or unreadable")
            return
        self.out.transactions.append({
            "type": type_,
            "amount_cents": amount,
            "effective_date": effective_date,
            "status": "draft",
            "confidence": confidence,
            "source_page": page,
            "source_quote": quote,
            "source_field": source_field,
            "holding_id": self.holding_id,
            "round_id": self.round_id,
        })

    def header_txn(self, type_, field_name, date_field, amount=None, source_field=None, extra_conf=()):
        meta = _meta(self.x, field_name)
        self.txn(
            type_,
            self.x.get(f"{field_name}_cents") if amount is None else amount,
            self.x.get(date_field),
            source_field or field_name,
            _min_conf(meta.get("confidence"), _meta(self.x, date_field).get("confidence"), *extra_conf),
            meta.get("page"),
            meta.get("quote"),
        )

    def item_txns(self, doc_type, date_field):
        wanted = _ITEM_ROWS[doc_type]
        date_conf = _meta(self.x, date_field).get("confidence")
        for i, item in _items(self.x):
            source = f"line_items[{i}]"
            if item.get("item_type") in wanted:
                self.txn(item["item_type"], item.get("amount_cents"), self.x.get(date_field), source,
                         _min_conf(item.get("confidence"), date_conf), item.get("page"), item.get("quote"))
            else:
                self.out.not_imported.append((source, item.get("item_type"), item.get("description")))


def _capital_call(b: _Builder) -> None:
    items = _items(b.x)
    calls = [(i, it) for i, it in items if it.get("item_type") == "capital_call"]
    fees = [(i, it) for i, it in items if it.get("item_type") == "fee"]
    total = b.x.get("total_called_amount_cents")
    call_sum, fee_sum = _sum(calls), _sum(fees)
    fee_inclusive = (
        _is_cents(total) and calls and fees and call_sum is not None and fee_sum
        and total == call_sum + fee_sum
    )
    if fee_inclusive:
        b.header_txn("capital_call", "total_called_amount", "notice_date", amount=total - fee_sum,
                     source_field=FEE_INCLUSIVE_SOURCE_FIELD,
                     extra_conf=[it.get("confidence") for _, it in fees])
    else:
        b.header_txn("capital_call", "total_called_amount", "notice_date")
    b.item_txns("capital_call", "notice_date")


def _distribution(b: _Builder) -> None:
    b.header_txn("distribution", "gross_distribution_amount", "payment_date")
    b.item_txns("distribution", "payment_date")
    roc = b.x.get("return_of_capital_amount_cents")
    if roc is not None and (not _is_cents(roc) or roc > 0):
        b.header_txn("return_of_capital", "return_of_capital_amount", "payment_date",
                     source_field=ROC_SOURCE_FIELD)


def _statement(b: _Builder) -> None:
    for i, item in _items(b.x):  # statements have no line items today; never rows
        b.out.not_imported.append((f"line_items[{i}]", item.get("item_type"), item.get("description")))
    as_of, ending = b.x.get("as_of_date"), b.x.get("ending_capital_amount_cents")
    if not isinstance(as_of, date) or not _is_cents(ending):
        what = "as_of_date" if not isinstance(as_of, date) else "ending_capital_amount"
        b.out.skipped.append(f"statement: {what} is missing or unreadable")
        return

    def optional(name):
        value = b.x.get(f"{name}_cents")
        return value if _is_cents(value) else None

    b.out.statements.append({
        "holding_id": b.holding_id,
        "as_of_date": as_of,
        "ending_capital_cents": ending,
        "contributions_to_date_cents": optional("contributions_to_date"),
        "distributions_to_date_cents": optional("distributions_to_date"),
        "status": "draft",
    })


_BUILDERS = {
    "capital_call": _capital_call,
    "distribution": _distribution,
    "capital_account_statement": _statement,
}


def build_drafts(doc_type: str, extraction: dict, holding_id: int | None = None,
                 round_id: int | None = None) -> DraftSet:
    """Draft rows for one document. round_id applies to calls and distributions only."""
    if doc_type not in _BUILDERS:
        raise ValueError(f"no draft mapping for document type {doc_type!r}")
    b = _Builder(extraction, holding_id, round_id if doc_type != "capital_account_statement" else None)
    _BUILDERS[doc_type](b)
    return b.out
