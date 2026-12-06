"""Capital call notice rules."""
from __future__ import annotations

from rules.common import E, W, cents, date_of, fmt, line_items, sum_cents
from validation import Finding, RuleConfig

CODES = {
    "due_before_notice": E,
    "call_total_mismatch": E,
    "no_call_line_items": W,
    "commitment_exceeded": W,
    "zero_call": W,
}


def run(extraction: dict, config: RuleConfig) -> list[Finding]:
    out: list[Finding] = []

    notice, due = date_of(extraction, "notice_date"), date_of(extraction, "due_date")
    if notice and due and due < notice:
        out.append(Finding("due_before_notice", E, "due_date",
                           f"due_date {due.isoformat()} is before notice_date {notice.isoformat()}."))

    total = cents(extraction, "total_called_amount")
    calls = line_items(extraction, "capital_call")
    if not calls:
        out.append(Finding("no_call_line_items", W, "line_items",
                           "No capital_call line items were extracted, so total_called_amount "
                           "could not be checked against them."))
    else:
        call_sum = sum_cents(calls)
        fee_sum = sum_cents(line_items(extraction, "fee"))
        # Notices state either the called amount or the total due (calls plus fees).
        # "other" items are never part of either total.
        if total is not None and call_sum is not None:
            accepted = {call_sum} | ({call_sum + fee_sum} if fee_sum else set())
            if total not in accepted:
                with_fees = f" or {fmt(call_sum + fee_sum)} with fees" if fee_sum else ""
                out.append(Finding("call_total_mismatch", E, "total_called_amount",
                                   f"total_called_amount {fmt(total)} does not equal the sum of capital_call "
                                   f"line items ({fmt(call_sum)}){with_fees}."))

    commitment = cents(extraction, "commitment_amount")
    if total is not None and commitment is not None and total > commitment:
        out.append(Finding("commitment_exceeded", W, "total_called_amount",
                           f"total_called_amount {fmt(total)} is greater than commitment_amount {fmt(commitment)}."))
    if total == 0:
        out.append(Finding("zero_call", W, "total_called_amount", "total_called_amount is zero."))
    return out
