"""Holding matcher: the (investor, fund) pair."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from matching.result import Candidate, MatchResult
from models import Holding


def match_holding(investor_id: int, fund_id: int, db: Session) -> MatchResult:
    holding = db.scalar(select(Holding).where(Holding.investor_id == investor_id, Holding.fund_id == fund_id))
    query = f"investor {investor_id} / fund {fund_id}"
    if holding is None:
        return MatchResult("not_found", query=query, note=f"Investor {investor_id} has no holding in fund {fund_id}.")
    return MatchResult("matched", entity_id=holding.id, method="lookup", score=1.0,
                       candidates=[Candidate(holding.id, f"holding {holding.id}", 1.0)], query=query)
