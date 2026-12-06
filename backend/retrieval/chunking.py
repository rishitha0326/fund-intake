"""Split page text into chunks for the FTS5 index (Part 12). Pure functions.

chunk_page keeps the page whole when it fits in max_chars. Otherwise it splits
on blank lines (paragraphs) and packs whole paragraphs greedily. A paragraph
that is itself too long is split on single line breaks, then on sentence ends,
then on spaces, each level only when the level above leaves a piece over the
limit. Nothing is ever cut inside a word: a single word longer than max_chars
becomes its own chunk.

Every chunk is page_text[char_start:char_end] exactly, so a citation can point
back into the page. Overlap is added only between the chunks of one paragraph
that had to be split: each continuation chunk starts up to `overlap` characters
earlier, at a word start, and the paragraph's pieces are sized to max_chars -
overlap so the chunk stays within max_chars.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_CHARS = 800
OVERLAP = 120

# Separators inside a paragraph, coarsest first. The last level splits on any
# whitespace, so a piece that is still too long is a single word.
_PARAGRAPH_SEP = re.compile(r"\n[ \t]*\n\s*")
_LEVELS = (
    re.compile(r"\n"),
    re.compile(r"(?<=[.!?;:])\s+"),
    re.compile(r"\s+"),
)

Span = tuple[int, int]


@dataclass(frozen=True)
class Chunk:
    page_number: int
    chunk_index: int  # 0-based within the page
    text: str
    char_start: int
    char_end: int


def _trim(text: str, start: int, end: int) -> Span | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if start < end else None


def _split(text: str, start: int, end: int, pattern: re.Pattern) -> list[Span]:
    """Trimmed, non-empty pieces of text[start:end] between separator matches."""
    spans, cursor = [], start
    for m in pattern.finditer(text, start, end):
        if (span := _trim(text, cursor, m.start())):
            spans.append(span)
        cursor = m.end()
    if (span := _trim(text, cursor, end)):
        spans.append(span)
    return spans


def _pack(spans: list[Span], budget: int) -> list[Span]:
    """Merge consecutive spans while the merged span fits in budget."""
    out: list[Span] = []
    for s, e in spans:
        if out and e - out[-1][0] <= budget:
            out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def _pieces(text: str, start: int, end: int, budget: int, level: int = 0) -> list[Span]:
    """Split text[start:end] into spans of at most budget characters (a single
    over-long word excepted), using the coarsest separator that is needed."""
    if end - start <= budget or level >= len(_LEVELS):
        return [(start, end)]
    units = _split(text, start, end, _LEVELS[level])
    if len(units) <= 1:
        return _pieces(text, start, end, budget, level + 1)
    expanded: list[Span] = []
    for s, e in units:
        expanded.extend(_pieces(text, s, e, budget, level + 1) if e - s > budget else [(s, e)])
    return _pack(expanded, budget)


def _overlap_start(text: str, para_start: int, start: int, overlap: int) -> int:
    """Move start back by up to overlap characters, landing on a word start."""
    new = max(para_start, start - overlap)
    if new > para_start and not text[new - 1].isspace():
        while new < start and not text[new].isspace():  # skip the partial word
            new += 1
    while new < start and text[new].isspace():
        new += 1
    return new


def chunk_page(page_number: int, text: str, max_chars: int = MAX_CHARS, overlap: int = OVERLAP,
               has_text: bool = True) -> list[Chunk]:
    """Chunks of one page's text. Pages without a text layer (has_text False) and
    empty or whitespace-only text give no chunks."""
    if max_chars <= 0 or overlap < 0 or overlap >= max_chars:
        raise ValueError("need max_chars > 0 and 0 <= overlap < max_chars")
    if not has_text or not text or not text.strip():
        return []

    spans: list[Span] = []
    whole = _trim(text, 0, len(text))
    if whole[1] - whole[0] <= max_chars:
        spans = [whole]
    else:
        pending: list[Span] = []  # whole paragraphs waiting to be packed
        for p_start, p_end in _split(text, 0, len(text), _PARAGRAPH_SEP):
            if p_end - p_start <= max_chars:
                pending.append((p_start, p_end))
                continue
            spans.extend(_pack(pending, max_chars))
            pending = []
            pieces = _pieces(text, p_start, p_end, max_chars - overlap)
            spans.append(pieces[0])
            for s, e in pieces[1:]:
                o = _overlap_start(text, p_start, s, overlap)
                spans.append((o, e) if e - o <= max_chars else (s, e))  # an over-long word gets no overlap
        spans.extend(_pack(pending, max_chars))

    return [Chunk(page_number, i, text[s:e], s, e) for i, (s, e) in enumerate(spans)]


def build_header(document, fund=None, investor=None, holding=None) -> str:
    """Short metadata line indexed with every chunk of a document, e.g.
    "Fund: Granite Peak Capital Partners III | Investor: Alder Family Trust |
    Type: capital_call | Notice: 2026-11-14".

    Fund and investor names come only from the matched entities (Part 7), never
    from the model's extraction: an unmatched fund or investor is left out, not
    guessed. holding is accepted for the caller's convenience (the indexer loads
    fund and investor through it); its own columns add nothing searchable. The
    date is the document's notice date, or as-of date for a statement, from the
    stored extraction. Any missing part is omitted."""
    parts = []
    if fund is not None and getattr(fund, "name", None):
        parts.append(f"Fund: {fund.name}")
    if investor is not None and getattr(investor, "name", None):
        parts.append(f"Investor: {investor.name}")
    doc_type = getattr(document, "doc_type", None)
    if doc_type:
        parts.append(f"Type: {doc_type}")
    label, value = document_date(document)
    if value:
        parts.append(f"{label}: {value}")
    return " | ".join(parts)


def document_date(document) -> tuple[str, str | None]:
    """("Notice", "2026-11-14") or ("As of", "2026-09-30"), from extraction_json."""
    import json

    raw = getattr(document, "extraction_json", None)
    if not raw:
        return "Notice", None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return "Notice", None
    for key, label in (("notice_date", "Notice"), ("as_of_date", "As of")):
        field = data.get(key)
        value = field.get("value") if isinstance(field, dict) else field
        if isinstance(value, str) and value:
            return label, value
    return "Notice", None
