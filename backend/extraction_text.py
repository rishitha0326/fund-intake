"""Per-page text extraction. No model calls.

pdfplumber is the primary extractor; pypdf is the per-page fallback when
pdfplumber returns None or raises. Pages without a usable text layer (scanned
or image-only) come back with has_text=False; Part 5 sends those PDFs to
Claude directly instead of OCR'ing them here.
"""
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pdfplumber
from pypdf import PdfReader

log = logging.getLogger(__name__)

MIN_TEXT_CHARS = 20  # cleaned text shorter than this is not a usable text layer

_SPACE_RUN = re.compile(r"[ \t\f\v]+")
_EXCESS_BLANK_LINES = re.compile(r"\n{4,}")  # 3+ blank lines = 4+ newlines


@dataclass(frozen=True)
class PageText:
    page_number: int  # 1-based
    text: str
    char_count: int
    has_text: bool


def clean_text(raw: str | None) -> str:
    """Normalize extracted text without dropping any content."""
    if not raw:
        return ""
    text = unicodedata.normalize("NFKC", raw)
    text = text.replace(" ", " ")  # NFKC already maps NBSP; kept explicit
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_SPACE_RUN.sub(" ", line).rstrip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = _EXCESS_BLANK_LINES.sub("\n\n\n", text)
    return text.strip("\n")


def _page(page_number: int, raw: str | None) -> PageText:
    text = clean_text(raw)
    return PageText(
        page_number=page_number,
        text=text,
        char_count=len(text),
        has_text=len(text.strip()) >= MIN_TEXT_CHARS,
    )


def _pypdf_page_text(reader: PdfReader | None, index: int) -> str | None:
    if reader is None:
        return None
    try:
        return reader.pages[index].extract_text()
    except Exception as e:
        log.warning("pypdf could not extract page %d: %s", index + 1, e)
        return None


def extract_pages(pdf_path: str | Path) -> list[PageText]:
    """Return one PageText per page, in order. Raises if the PDF cannot be opened."""
    pdf_path = Path(pdf_path)
    reader: PdfReader | None = None

    def fallback_reader() -> PdfReader | None:
        nonlocal reader
        if reader is None:
            try:
                reader = PdfReader(pdf_path)
            except Exception as e:
                log.warning("pypdf could not open %s: %s", pdf_path.name, e)
        return reader

    # Opening must succeed: a file neither library can open is an error, not an empty document.
    with pdfplumber.open(pdf_path) as pdf:
        pages: list[PageText] = []
        for index, page in enumerate(pdf.pages):
            try:
                raw = page.extract_text(layout=False)
            except Exception as e:
                log.warning("pdfplumber failed on page %d of %s: %s", index + 1, pdf_path.name, e)
                raw = None
            if raw is None:
                raw = _pypdf_page_text(fallback_reader(), index)
            pages.append(_page(index + 1, raw))
    return pages
