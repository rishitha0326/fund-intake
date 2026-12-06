"""Capital account statement rules.

ending_capital_negative is not a separate rule: a negative ending_capital_amount
is already reported by the shared negative_amount check.
"""
from __future__ import annotations

from rules.common import W, cents, fmt
from validation import Finding, RuleConfig

CODES = {
    "contributions_exceed_commitment": W,
    "distributions_exceed_contributions": W,
}


def run(extraction: dict, config: RuleConfig) -> list[Finding]:
    out: list[Finding] = []
    commitment = cents(extraction, "commitment_amount")
    contributions = cents(extraction, "contributions_to_date")
    distributions = cents(extraction, "distributions_to_date")

    if contributions is not None and commitment is not None and contributions > commitment:
        out.append(Finding("contributions_exceed_commitment", W, "contributions_to_date",
                           f"contributions_to_date {fmt(contributions)} is greater than "
                           f"commitment_amount {fmt(commitment)}."))
    if distributions is not None and contributions is not None and distributions > contributions:
        # Possible in a fund that has returned more than was paid in, so only a warning.
        out.append(Finding("distributions_exceed_contributions", W, "distributions_to_date",
                           f"distributions_to_date {fmt(distributions)} is greater than "
                           f"contributions_to_date {fmt(contributions)}."))
    return out
