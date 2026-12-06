"""Keyword search over chunks with SQLite FTS5 and BM25 (Part 12). No model calls.

The user's words never reach FTS5 syntax: sanitize_query drops operators and
punctuation and quotes every remaining term, so "a AND (b" is the same search
as "a b" (every term must appear, in the text or the header).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from models import DOC_TYPES

DEFAULT_LIMIT = 8
MAX_LIMIT = 25
MAX_QUERY_CHARS = 300
SNIPPET_TOKENS = 24
FTS_OPERATORS = {"AND", "OR", "NOT", "NEAR"}
# Anything that is not a letter or digit separates terms, as in the unicode61
# tokenizer (which also treats "_" as a separator). That removes quotes,
# parentheses, colons, asterisks, carets, plus signs, hyphens and the rest.
_SEPARATORS = re.compile(r"[\W_]+", re.UNICODE)


@dataclass(frozen=True)
class SearchFilters:
    fund_id: int | None = None
    holding_id: int | None = None
    investor_id: int | None = None
    doc_type: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    posted_only: bool = False

    def __post_init__(self):
        if self.doc_type is not None and self.doc_type not in DOC_TYPES:
            raise ValueError(f"Unknown doc_type {self.doc_type!r}; expected one of {', '.join(DOC_TYPES)}")


@dataclass(frozen=True)
class SearchHit:
    chunk_id: int
    document_id: int
    filename: str
    doc_type: str | None
    page_number: int
    snippet: str
    score: float  # -bm25: higher is more relevant
    char_start: int | None
    char_end: int | None
    fund_id: int | None
    holding_id: int | None

    def to_dict(self) -> dict:
        return asdict(self)


def sanitize_query(query: str | None) -> str:
    """Terms as quoted FTS5 strings joined by spaces (implicit AND), at most
    MAX_QUERY_CHARS long. Operators (AND, OR, NOT, NEAR in capitals, as FTS5
    reads them) are dropped; lowercase "and"/"not" stay ordinary words. Repeated
    terms are kept once. "" when nothing searchable is left."""
    terms, seen, length = [], set(), 0
    for term in _SEPARATORS.split(query or ""):
        if not term or term in FTS_OPERATORS or term.casefold() in seen:
            continue
        quoted = f'"{term}"'
        added = len(quoted) + (1 if terms else 0)
        if length + added > MAX_QUERY_CHARS:
            break
        terms.append(quoted)
        seen.add(term.casefold())
        length += added
    return " ".join(terms)


# The document's date for date_from/date_to: notice_date (calls, distributions)
# or as_of_date (statements) from the stored extraction.
_DOC_DATE = ("COALESCE(json_extract(d.extraction_json, '$.notice_date.value'), "
             "json_extract(d.extraction_json, '$.as_of_date.value'))")


def search_chunks(query: str | None, filters: SearchFilters | None = None, limit: int = DEFAULT_LIMIT,
                  db: Session | None = None) -> list[SearchHit]:
    if db is None:
        raise TypeError("search_chunks needs a db session")
    filters = filters or SearchFilters()
    match = sanitize_query(query)
    if not match:
        return []
    limit = max(1, min(int(limit), MAX_LIMIT))

    where = ["chunks_fts MATCH :match", "d.status != 'rejected'"]
    params: dict = {"match": match, "limit": limit}
    if filters.fund_id is not None:
        where.append("d.fund_id = :fund_id")
        params["fund_id"] = filters.fund_id
    if filters.holding_id is not None:
        where.append("d.holding_id = :holding_id")
        params["holding_id"] = filters.holding_id
    if filters.investor_id is not None:
        where.append("d.holding_id IN (SELECT id FROM holdings WHERE investor_id = :investor_id)")
        params["investor_id"] = filters.investor_id
    if filters.doc_type is not None:
        where.append("d.doc_type = :doc_type")
        params["doc_type"] = filters.doc_type
    if filters.date_from is not None:
        where.append(f"{_DOC_DATE} >= :date_from")
        params["date_from"] = filters.date_from.isoformat()
    if filters.date_to is not None:
        where.append(f"{_DOC_DATE} <= :date_to")
        params["date_to"] = filters.date_to.isoformat()
    if filters.posted_only:
        where.append("(EXISTS (SELECT 1 FROM transactions t WHERE t.document_id = d.id AND t.status = 'posted')"
                     " OR EXISTS (SELECT 1 FROM statements s WHERE s.document_id = d.id AND s.status = 'posted'))")

    sql = f"""
        SELECT c.id, c.document_id, d.filename, d.doc_type, c.page_number,
               snippet(chunks_fts, -1, '[', ']', '…', {SNIPPET_TOKENS}) AS snippet,
               bm25(chunks_fts) AS rank, c.char_start, c.char_end, d.fund_id, d.holding_id
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.rowid
        JOIN documents d ON d.id = c.document_id
        WHERE {' AND '.join(where)}
        ORDER BY rank, c.document_id, c.page_number, c.chunk_index, c.id
        LIMIT :limit
    """
    rows = db.execute(text(sql), params).all()
    return [
        SearchHit(chunk_id=r[0], document_id=r[1], filename=r[2], doc_type=r[3], page_number=r[4],
                  snippet=r[5], score=-r[6], char_start=r[7], char_end=r[8],
                  fund_id=r[9], holding_id=r[10])
        for r in rows
    ]
