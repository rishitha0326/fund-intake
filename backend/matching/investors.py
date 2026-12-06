"""Investor matcher: account number first, then name within the fund's holders.

Never picks silently: an account number that belongs to an investor outside
the fund, or that disagrees with a name match, is ambiguous.
"""
from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from matching.normalize import normalize_account, normalize_name
from matching.result import Candidate, MatchResult, decide_fuzzy
from models import Fund, Holding, Investor


def _holders(db: Session, fund_id: int | None) -> list[Investor]:
    q = select(Investor).order_by(Investor.id)
    if fund_id is not None:
        q = q.join(Holding, Holding.investor_id == Investor.id).where(Holding.fund_id == fund_id)
    return list(db.scalars(q))


def match_investor_name(investor_name: str | None, pool: list[Investor]) -> MatchResult:
    if not investor_name or not normalize_name(investor_name):
        return MatchResult("not_found", query=investor_name, note="No investor name was extracted.")
    query = normalize_name(investor_name)
    exact = [i for i in pool if normalize_name(i.name) == query]
    if len(exact) == 1:
        return MatchResult("matched", entity_id=exact[0].id, method="exact_name", score=1.0,
                           candidates=[Candidate(exact[0].id, exact[0].name, 1.0)], query=investor_name)
    if len(exact) > 1:
        return MatchResult("ambiguous", query=investor_name, score=1.0,
                           candidates=[Candidate(i.id, i.name, 1.0) for i in exact[:3]],
                           note=f"{len(exact)} investors share the normalized name {query!r}.")
    scored = {i.id: (i.name, fuzz.token_sort_ratio(query, normalize_name(i.name))) for i in pool}
    return decide_fuzzy(scored, config.INVESTOR_FUZZY_THRESHOLD, config.MATCH_TIE_MARGIN,
                        investor_name, "investor")


def match_investor(investor_name: str | None, account_number: str | None, fund_id: int | None,
                   db: Session) -> MatchResult:
    scope = "in the fund" if fund_id is not None else "among all investors"
    holders = _holders(db, fund_id)
    by_name = match_investor_name(investor_name, holders)
    if by_name.status == "not_found" and investor_name:
        by_name.note = f"{by_name.note} Searched {scope}."

    account = normalize_account(account_number) if account_number else ""
    if not account:
        return by_name

    owners = [i for i in db.scalars(select(Investor).order_by(Investor.id))
              if i.account_number and normalize_account(i.account_number) == account]
    if len(owners) > 1:
        return MatchResult("ambiguous", query=account_number, method="account_number", score=1.0,
                           candidates=[Candidate(i.id, i.name, 1.0) for i in owners[:3]],
                           note=f"Account number {account_number} is on {len(owners)} investors.")
    if not owners:
        if by_name.status == "matched":
            by_name.note = f"Account number {account_number} is not on file; matched by name."
        return by_name

    owner = owners[0]
    owner_candidate = Candidate(owner.id, owner.name, 1.0)
    if fund_id is not None and owner.id not in {i.id for i in holders}:
        fund = db.get(Fund, fund_id)
        return MatchResult(
            "ambiguous", query=account_number, method="account_number", score=1.0,
            candidates=[owner_candidate],
            note=(f"Account number {account_number} belongs to {owner.name}, "
                  f"who does not hold {fund.name if fund else f'fund {fund_id}'}."),
        )
    if by_name.status == "matched" and by_name.entity_id != owner.id:
        named = by_name.candidates[0]
        return MatchResult(
            "ambiguous", query=f"{investor_name} / {account_number}", method="account_number", score=1.0,
            candidates=[owner_candidate, named], conflict=True,
            note=(f"Account number {account_number} belongs to {owner.name}, "
                  f"but the name {investor_name!r} matches {named.label} "
                  f"({by_name.method}, {named.score * 100:.0f})."),
        )
    note = None
    if by_name.status != "matched" and investor_name:
        note = f"Matched by account number; the name {investor_name!r} did not match {owner.name}."
    return MatchResult("matched", entity_id=owner.id, method="account_number", score=1.0,
                       candidates=[owner_candidate], query=account_number, note=note)
