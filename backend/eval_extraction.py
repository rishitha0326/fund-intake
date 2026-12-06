"""Score an extraction against golden ground truth (Part 5).

Comparison rules:
- money: equal integer cents (money.to_cents), so "6250" equals "6250.00";
- dates: exact YYYY-MM-DD string;
- text (names, account numbers, currency, round number, line item type and
  description): exact match, no normalization.

Line items are compared by position. A missing or extra line item counts every
one of its fields as a mismatch. Confidence, page and quote are not scored.
"""
from dataclasses import dataclass, field

from extraction_schemas import DATE_FIELDS, MONEY_FIELDS, Extraction
from money import to_cents

KINDS = ("money", "date", "text")
_MISSING = "<missing>"


@dataclass(frozen=True)
class Mismatch:
    field: str
    kind: str
    expected: object
    actual: object

    def __str__(self) -> str:
        return f"{self.field} ({self.kind}): expected {self.expected!r}, got {self.actual!r}"


@dataclass
class ScoreReport:
    totals: dict[str, int] = field(default_factory=lambda: dict.fromkeys(KINDS, 0))
    correct: dict[str, int] = field(default_factory=lambda: dict.fromkeys(KINDS, 0))
    mismatches: list[Mismatch] = field(default_factory=list)

    def accuracy(self, kind: str | None = None) -> float:
        """Share of fields that match, for one kind or overall. 1.0 when there is nothing to score."""
        kinds = KINDS if kind is None else (kind,)
        total = sum(self.totals[k] for k in kinds)
        return 1.0 if total == 0 else sum(self.correct[k] for k in kinds) / total

    @property
    def money_accuracy(self) -> float:
        return self.accuracy("money")

    @property
    def date_accuracy(self) -> float:
        return self.accuracy("date")

    @property
    def text_accuracy(self) -> float:
        return self.accuracy("text")

    def summary(self) -> str:
        parts = [
            f"{k} {self.correct[k]}/{self.totals[k]} ({self.accuracy(k):.0%})" for k in KINDS
        ]
        return ", ".join(parts)


def _money_equal(expected, actual) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    try:
        return to_cents(str(expected)) == to_cents(str(actual))
    except (ValueError, TypeError):
        return False


def _compare(report: ScoreReport, name: str, kind: str, expected, actual) -> None:
    report.totals[kind] += 1
    ok = _money_equal(expected, actual) if kind == "money" else expected == actual
    if ok:
        report.correct[kind] += 1
    else:
        report.mismatches.append(Mismatch(name, kind, expected, actual))


def _kind(name: str) -> str:
    if name in MONEY_FIELDS:
        return "money"
    if name in DATE_FIELDS:
        return "date"
    return "text"


def score(extraction: Extraction, expected: dict) -> ScoreReport:
    """expected is a golden dict: {"doc_type", "fields": {...}, "line_items": [...]}."""
    report = ScoreReport()
    for name, exp_value in expected["fields"].items():
        f = getattr(extraction, name, None)
        actual = f.value if f is not None else _MISSING
        _compare(report, name, _kind(name), exp_value, actual)

    actual_items = [
        {"item_type": i.item_type, "description": i.description, "amount": i.amount.value}
        for i in getattr(extraction, "line_items", [])
    ]
    expected_items = expected.get("line_items", [])
    for idx in range(max(len(expected_items), len(actual_items))):
        exp = expected_items[idx] if idx < len(expected_items) else {}
        act = actual_items[idx] if idx < len(actual_items) else {}
        for key, kind in (("item_type", "text"), ("description", "text"), ("amount", "money")):
            _compare(report, f"line_items[{idx}].{key}", kind,
                     exp.get(key, _MISSING), act.get(key, _MISSING))
    return report
