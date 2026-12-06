"""MatchResult: the outcome of one matcher."""
from dataclasses import dataclass, field
from typing import Literal

Status = Literal["matched", "ambiguous", "not_found"]
# "lookup": holding and round are found by key (ids, round number), not by name.
Method = Literal["account_number", "exact_name", "alias", "fuzzy_name", "lookup", "manual", "none"]


@dataclass
class Candidate:
    id: int
    label: str
    score: float  # 0 to 1

    def to_dict(self) -> dict:
        return {"id": self.id, "label": self.label, "score": round(self.score, 4)}


@dataclass
class MatchResult:
    status: Status
    entity_id: int | None = None
    method: Method = "none"
    score: float = 0.0  # 0 to 1
    candidates: list[Candidate] = field(default_factory=list)  # top 3, best first
    query: str | None = None  # the extracted value that was matched
    note: str | None = None  # why it is ambiguous or not found, in words
    conflict: bool = False  # account number and name point to different investors

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "entity_id": self.entity_id,
            "method": self.method,
            "score": round(self.score, 4),
            "candidates": [c.to_dict() for c in self.candidates],
            "query": self.query,
            "note": self.note,
            "conflict": self.conflict,
        }


def top_candidates(scored: dict[int, tuple[str, float]], limit: int = 3) -> list[Candidate]:
    """scored: {id: (label, score 0-100)}. Best first; ties broken by id for stable output."""
    ranked = sorted(scored.items(), key=lambda kv: (-kv[1][1], kv[0]))
    return [Candidate(id_, label, score / 100) for id_, (label, score) in ranked[:limit]]


def decide_fuzzy(scored: dict[int, tuple[str, float]], threshold: float, margin: float,
                 query: str, kind: str) -> MatchResult:
    """Shared fuzzy decision: best >= threshold and a lead of at least `margin`
    points -> matched; best >= threshold but the runner-up within the margin ->
    ambiguous; otherwise not_found."""
    candidates = top_candidates(scored)
    if not candidates or candidates[0].score * 100 < threshold:
        best = f" (best {candidates[0].label} at {candidates[0].score * 100:.0f})" if candidates else ""
        return MatchResult("not_found", query=query, candidates=candidates,
                           note=f"No {kind} scored {threshold:.0f} or more{best}.")
    best = candidates[0]
    if len(candidates) > 1 and (best.score - candidates[1].score) * 100 < margin:
        return MatchResult("ambiguous", query=query, candidates=candidates, score=best.score,
                           note=f"Top {kind} candidates are within {margin:.0f} points of each other.")
    return MatchResult("matched", entity_id=best.id, method="fuzzy_name", score=best.score,
                       candidates=candidates, query=query)
