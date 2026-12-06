"""Round matcher (capital_call and distribution only).

Matches on (fund_id, round_type, round_number). Creating a missing round is the
only write any matcher performs; it is flushed into the caller's transaction
and committed (or rolled back) with the rest of the match.
"""
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from matching.result import Candidate, MatchResult
from models import Round

ROUND_TYPES = ("capital_call", "distribution")


@dataclass
class RoundOutcome:
    result: MatchResult
    created: bool = False


def _label(r: Round) -> str:
    return f"{r.round_type} round {r.round_number} (notice {r.notice_date})"


def match_round(fund_id: int, round_type: str, round_number, notice_date, db: Session) -> RoundOutcome:
    query = f"{round_type} round {round_number} (notice {notice_date})"
    if not isinstance(round_number, int) or isinstance(round_number, bool):
        return RoundOutcome(MatchResult("not_found", query=query,
                                        note="No usable round number was extracted."))
    if not isinstance(notice_date, date):
        notice_date = None

    existing = db.scalar(select(Round).where(
        Round.fund_id == fund_id, Round.round_type == round_type, Round.round_number == round_number))
    if existing is not None:
        candidate = Candidate(existing.id, _label(existing), 1.0)
        if existing.notice_date is not None and notice_date is not None and existing.notice_date != notice_date:
            return RoundOutcome(MatchResult(
                "ambiguous", query=query, candidates=[candidate], conflict=True,
                note=(f"Round {round_number} already exists with notice date {existing.notice_date}; "
                      f"this document says {notice_date}. The stored round was not changed."),
            ))
        note = None if notice_date is not None else "No notice date was extracted; matched on round number."
        return RoundOutcome(MatchResult("matched", entity_id=existing.id, method="lookup", score=1.0,
                                        candidates=[candidate], query=query, note=note))

    if notice_date is None:
        # rounds.notice_date is NOT NULL, and nothing is guessed.
        return RoundOutcome(MatchResult("not_found", query=query,
                                        note="Round does not exist and no notice date was extracted to create it."))
    new = Round(fund_id=fund_id, round_type=round_type, round_number=round_number, notice_date=notice_date)
    db.add(new)
    db.flush()
    return RoundOutcome(MatchResult("matched", entity_id=new.id, method="lookup", score=1.0,
                                    candidates=[Candidate(new.id, _label(new), 1.0)], query=query,
                                    note="Round created."), created=True)
