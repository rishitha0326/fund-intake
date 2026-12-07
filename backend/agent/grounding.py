"""Grounding and citation checks for chat answers (Part 13, Step 5). Pure functions.

Amounts. extract_amounts finds money in the answer: a number after a currency
sign or code ("$1,234.56", "USD 1,234.56"), a number with thousands separators
("1,000"), or a number with exactly two decimals ("1234.56"). Not amounts:
plain integers ("2026", "round 4"), ISO dates, percentages ("10.00%") and
anything inside a citation. check_amounts compares each one, in cents, with the
money fields of this turn's query_transactions and get_holding_summary results
(every "123.45"-shaped string value except source_quote). Text from documents
(search snippets, page text, source quotes) never grounds an amount, so a
figure planted in a document cannot pass.

Citations. extract_citations parses [doc:ID p.N]; check_citations requires each
(ID, N) to be in the `source` lists the tools returned this turn.

missing_citations: an answer that states an amount but cites nothing also fails.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

Cents = int

CITATION_RE = re.compile(r"\[doc:\s*(\d+)\s+p\.?\s*(\d+)\s*\]", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_CURRENCY = r"(?:\$|USD\s?|US\$\s?|EUR\s?|€\s?|GBP\s?|£\s?|CAD\s?|CHF\s?)"
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_AMOUNT_RE = re.compile(
    rf"(?<![\w.,])(?:(?P<cur>{_CURRENCY})\s*(?P<n1>{_NUMBER})"
    rf"|(?P<n2>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?)"
    rf"|(?P<n3>\d+\.\d{{2}}))(?![\d%]|\.\d|,\d)",
    re.IGNORECASE,
)
_TOOL_MONEY_RE = re.compile(r"^-?\d+\.\d{2}$")
AMOUNT_TOOLS = ("query_transactions", "get_holding_summary")
_SKIP_KEYS = {"source_quote", "source", "snippet", "text"}

UNVERIFIED_NOTE = ("Some figures in this answer could not be verified against the records. "
                   "Check the source documents before using them.")


@dataclass(frozen=True)
class Citation:
    document_id: int
    page: int


@dataclass(frozen=True)
class UngroundedAmount:
    text: str
    cents: Cents


@dataclass(frozen=True)
class BadCitation:
    document_id: int
    page: int
    reason: str


def _to_cents(number: str) -> Cents | None:
    try:
        d = Decimal(number.replace(",", ""))
    except InvalidOperation:
        return None
    return int((d * 100).to_integral_value())


def _strip(text: str) -> str:
    text = CITATION_RE.sub(" ", text or "")
    return _ISO_DATE_RE.sub(" ", text)


def find_amounts(text: str) -> list[tuple[str, Cents]]:
    out = []
    for m in _AMOUNT_RE.finditer(_strip(text)):
        number = m.group("n1") or m.group("n2") or m.group("n3")
        cents = _to_cents(number)
        if cents is not None:
            out.append((m.group(0).strip(), cents))
    return out


def extract_amounts(text: str) -> list[Cents]:
    return [cents for _, cents in find_amounts(text)]


def _walk_money(node: Any, out: set[Cents]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k not in _SKIP_KEYS:
                _walk_money(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_money(v, out)
    elif isinstance(node, str) and _TOOL_MONEY_RE.match(node):
        out.add(_to_cents(node))


def tool_amounts(tool_results: Iterable[dict]) -> set[Cents]:
    """Cents values a tool result can ground. tool_results: [{"name", "result"}]."""
    out: set[Cents] = set()
    for item in tool_results:
        if item.get("name") in AMOUNT_TOOLS:
            _walk_money(item.get("result"), out)
    return out


def check_amounts(answer: str, tool_results: Iterable[dict]) -> list[UngroundedAmount]:
    allowed = tool_amounts(tool_results)
    return [UngroundedAmount(text, cents) for text, cents in find_amounts(answer) if cents not in allowed]


def extract_citations(answer: str) -> list[Citation]:
    seen, out = set(), []
    for m in CITATION_RE.finditer(answer or ""):
        c = Citation(int(m.group(1)), int(m.group(2)))
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def tool_sources(tool_results: Iterable[dict]) -> set[tuple[int, int]]:
    out = set()
    for item in tool_results:
        for s in (item.get("result") or {}).get("source") or []:
            if s.get("document_id") is not None and s.get("page") is not None:
                out.add((int(s["document_id"]), int(s["page"])))
    return out


def check_citations(citations: Iterable[Citation], sources: set[tuple[int, int]]) -> list[BadCitation]:
    docs = {d for d, _ in sources}
    bad = []
    for c in citations:
        if (c.document_id, c.page) in sources:
            continue
        reason = ("page not returned by a tool this turn" if c.document_id in docs
                  else "document not returned by a tool this turn")
        bad.append(BadCitation(c.document_id, c.page, reason))
    return bad


@dataclass
class GroundingCheck:
    passed: bool
    ungrounded_amounts: list[UngroundedAmount]
    bad_citations: list[BadCitation]
    missing_citations: bool
    citations: list[Citation]

    def problems(self) -> list[str]:
        out = [f"The amount {u.text} does not match any amount in the query_transactions or "
               f"get_holding_summary results." for u in self.ungrounded_amounts]
        out += [f"The citation [doc:{b.document_id} p.{b.page}] is invalid: {b.reason}." for b in self.bad_citations]
        if self.missing_citations:
            out.append("The answer states amounts but has no [doc:ID p.N] citation.")
        return out

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "ungrounded_amounts": [asdict(u) for u in self.ungrounded_amounts],
            "bad_citations": [asdict(b) for b in self.bad_citations],
            "missing_citations": self.missing_citations,
            "citations": [asdict(c) for c in self.citations],
        }


def check_answer(answer: str, tool_results: list[dict]) -> GroundingCheck:
    citations = extract_citations(answer)
    ungrounded = check_amounts(answer, tool_results)
    bad = check_citations(citations, tool_sources(tool_results))
    missing = bool(find_amounts(answer)) and not citations
    return GroundingCheck(passed=not ungrounded and not bad and not missing,
                          ungrounded_amounts=ungrounded, bad_citations=bad,
                          missing_citations=missing, citations=citations)


def dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)
