"""match_document: run the matchers in dependency order and build a MatchReport.

fund -> investor (scoped to the fund when matched) -> holding (needs both) ->
round (capital_call and distribution, needs the holding). A step that a failed
step blocks is recorded as skipped. Nothing here commits: a created round is
flushed into the caller's transaction.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from matching.funds import match_fund
from matching.holdings import match_holding
from matching.investors import match_investor
from matching.result import MatchResult
from matching.rounds import ROUND_TYPES, match_round
from models import Document

STEPS = ("fund", "investor", "holding", "round")

# (step, status, conflict) -> (alert type, severity)
ALERTS = {
    ("fund", "not_found", False): ("fund_unmatched", "warning"),
    ("fund", "ambiguous", False): ("fund_ambiguous", "error"),
    ("investor", "not_found", False): ("investor_unmatched", "warning"),
    ("investor", "ambiguous", False): ("investor_ambiguous", "error"),
    ("investor", "ambiguous", True): ("identity_conflict", "error"),
    ("holding", "not_found", False): ("holding_not_found", "warning"),
    ("round", "ambiguous", True): ("round_conflict", "error"),
    # Not in the Part 7 list: a round that cannot be found or created because
    # the round number (or, for a new round, the notice date) is missing.
    ("round", "not_found", False): ("round_unmatched", "warning"),
}
MATCHING_ALERT_TYPES = tuple(sorted({t for t, _ in ALERTS.values()}))


@dataclass
class MatchReport:
    doc_type: str | None
    steps: dict[str, MatchResult | None] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)  # step -> why it did not run
    round_created: bool = False
    matched_at: datetime | None = None

    def entity_id(self, step: str) -> int | None:
        r = self.steps.get(step)
        return r.entity_id if r is not None and r.status == "matched" else None

    @property
    def unresolved(self) -> list[tuple[str, MatchResult]]:
        return [(s, r) for s, r in self.steps.items() if r is not None and r.status != "matched"]

    @property
    def fully_matched(self) -> bool:
        return not self.unresolved and not self.skipped

    def to_dict(self) -> dict:
        return {
            "method": "automatic",
            "doc_type": self.doc_type,
            "fully_matched": self.fully_matched,
            "round_created": self.round_created,
            "fund_id": self.entity_id("fund"),
            "investor_id": self.entity_id("investor"),
            "holding_id": self.entity_id("holding"),
            "round_id": self.entity_id("round"),
            "steps": {s: (r.to_dict() if r is not None else None) for s, r in self.steps.items()},
            "skipped": self.skipped,
            "matched_at": self.matched_at.isoformat() if self.matched_at else None,
        }


def alert_for(step: str, result: MatchResult) -> tuple[str, str]:
    return ALERTS[(step, result.status, result.conflict)]


def match_document(document: Document, extraction: dict, db: Session) -> MatchReport:
    """extraction is parse_extraction.flatten_for_validation output (values, dates parsed)."""
    report = MatchReport(doc_type=document.doc_type, matched_at=datetime.now(timezone.utc))

    fund = match_fund(extraction.get("fund_name"), db)
    report.steps["fund"] = fund
    fund_id = report.entity_id("fund")

    investor = match_investor(extraction.get("investor_name"), extraction.get("account_number"), fund_id, db)
    if fund_id is not None and investor.status == "not_found":
        # Not among the fund's holders. If the investor is known at all, the
        # missing piece is the holding: say that (holding_not_found) rather
        # than investor_unmatched.
        anywhere = match_investor(extraction.get("investor_name"), extraction.get("account_number"), None, db)
        if anywhere.status == "matched":
            anywhere.note = "Matched among all investors; this investor holds no position in the matched fund."
            investor = anywhere
    report.steps["investor"] = investor
    investor_id = report.entity_id("investor")

    if fund_id is None or investor_id is None:
        blocked_by = "fund" if fund_id is None else "investor"
        report.skipped["holding"] = f"{blocked_by} not matched"
        if document.doc_type in ROUND_TYPES:
            report.skipped["round"] = f"{blocked_by} not matched"
        return report

    report.steps["holding"] = match_holding(investor_id, fund_id, db)
    if document.doc_type not in ROUND_TYPES:
        return report
    if report.entity_id("holding") is None:
        report.skipped["round"] = "holding not matched"
        return report

    outcome = match_round(fund_id, document.doc_type, extraction.get("round_number"),
                          extraction.get("notice_date"), db)
    report.steps["round"] = outcome.result
    report.round_created = outcome.created
    return report
