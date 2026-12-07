"""Distribution notice rules."""
from __future__ import annotations

from rules.common import E, W, is_cents, cents, date_of, fmt, line_items, sum_cents
from validation import Finding, RuleConfig

CODES = {
    "payment_before_notice": E,
    "net_mismatch": E,
    "return_of_capital_exceeds_gross": E,
    "return_of_capital_mismatch": W,
}


def run(extraction: dict, config: RuleConfig) -> list[Finding]:
    out: list[Finding] = []

    notice, payment = date_of(extraction, "notice_date"), date_of(extraction, "payment_date")
    if notice and payment and payment < notice:
        out.append(Finding("payment_before_notice", E, "payment_date",
                           f"payment_date {payment.isoformat()} is before notice_date {notice.isoformat()}."))

    gross = cents(extraction, "gross_distribution_amount")
    net = cents(extraction, "net_distribution_amount")
    fee_sum = sum_cents(line_items(extraction, "fee"))  # 0 when there are no fee lines
    # Negative "other" items are deductions such as tax withholding. Positive ones are
    # left out: the document does not say whether they are inside the gross.
    others = [(i, li) for i, li in line_items(extraction, "other")
              if is_cents(li.get("amount_cents")) and li["amount_cents"] < 0]
    withheld = -sum(li["amount_cents"] for _, li in others)
    if gross is not None and net is not None and fee_sum is not None and net != gross - fee_sum - withheld:
        less = f" minus fees {fmt(fee_sum)}"
        if withheld:
            less += f" and other deductions {fmt(withheld)}"
        out.append(Finding("net_mismatch", E, "net_distribution_amount",
                           f"net_distribution_amount {fmt(net)} does not equal gross_distribution_amount "
                           f"{fmt(gross)}{less} ({fmt(gross - fee_sum - withheld)})."))

    roc = cents(extraction, "return_of_capital_amount")
    if roc is not None and gross is not None and roc > gross:
        out.append(Finding("return_of_capital_exceeds_gross", E, "return_of_capital_amount",
                           f"return_of_capital_amount {fmt(roc)} is greater than "
                           f"gross_distribution_amount {fmt(gross)}."))

    roc_items = line_items(extraction, "return_of_capital")
    roc_sum = sum_cents(roc_items)
    if roc_items and roc is not None and roc_sum is not None and roc != roc_sum:
        out.append(Finding("return_of_capital_mismatch", W, "return_of_capital_amount",
                           f"return_of_capital_amount {fmt(roc)} does not equal the sum of "
                           f"return_of_capital line items ({fmt(roc_sum)})."))
    return out
