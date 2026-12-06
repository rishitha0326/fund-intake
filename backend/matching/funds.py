"""Fund matcher: exact name, then alias, then rapidfuzz token_set_ratio."""
from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from matching.normalize import normalize_fund_name
from matching.result import Candidate, MatchResult, decide_fuzzy
from models import Fund


def _aliases(fund: Fund) -> list[str]:
    return [a.strip() for a in (fund.aliases or "").split(",") if a.strip()]


def match_fund(fund_name: str | None, db: Session) -> MatchResult:
    if not fund_name or not normalize_fund_name(fund_name):
        return MatchResult("not_found", query=fund_name, note="No fund name was extracted.")
    query = normalize_fund_name(fund_name)
    funds = list(db.scalars(select(Fund).order_by(Fund.id)))

    for method, names_of in (("exact_name", lambda f: [f.name]), ("alias", _aliases)):
        hits = [f for f in funds if any(normalize_fund_name(n) == query for n in names_of(f))]
        if len(hits) == 1:
            return MatchResult("matched", entity_id=hits[0].id, method=method, score=1.0,
                               candidates=[Candidate(hits[0].id, hits[0].name, 1.0)], query=fund_name)
        if len(hits) > 1:
            return MatchResult("ambiguous", query=fund_name, score=1.0,
                               candidates=[Candidate(f.id, f.name, 1.0) for f in hits[:3]],
                               note=f"{len(hits)} funds share this normalized {method.replace('_', ' ')}.")

    # Best score per fund over its name and aliases, so one fund is one candidate.
    scored: dict[int, tuple[str, float]] = {}
    for f in funds:
        best = max(fuzz.token_set_ratio(query, normalize_fund_name(n)) for n in [f.name, *_aliases(f)])
        scored[f.id] = (f.name, best)
    result = decide_fuzzy(scored, config.FUND_FUZZY_THRESHOLD, config.MATCH_TIE_MARGIN, fund_name, "fund")
    return result
