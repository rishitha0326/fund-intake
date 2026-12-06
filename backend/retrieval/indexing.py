"""Build a document's chunks (Part 12). Read-only with respect to the ledger."""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from models import Chunk, Document, DocumentPage, Fund, Holding, Investor
from retrieval.chunking import build_header, chunk_page


def document_header(db: Session, doc: Document) -> str:
    """Header from the matched entities: the holding gives fund and investor;
    without a holding, a matched fund alone still gives the fund name."""
    holding = db.get(Holding, doc.holding_id) if doc.holding_id else None
    fund_id = holding.fund_id if holding else doc.fund_id
    fund = db.get(Fund, fund_id) if fund_id else None
    investor = db.get(Investor, holding.investor_id) if holding else None
    return build_header(doc, fund, investor, holding)


def index_document(document_id: int, db: Session) -> int:
    """Replace the document's chunks with fresh ones built from document_pages,
    in one transaction (the FTS triggers update chunks_fts in the same one).
    Idempotent: the same pages and match give the same rows. Returns the number
    of chunks written. Raises LookupError for an unknown document."""
    doc = db.get(Document, document_id)
    if doc is None:
        raise LookupError(f"Document {document_id} not found")
    try:
        header = document_header(db, doc)
        pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == doc.id)
                           .order_by(DocumentPage.page_number)).all()
        db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
        rows = [
            Chunk(document_id=doc.id, page_number=c.page_number, chunk_index=c.chunk_index, text=c.text,
                  header=header, char_start=c.char_start, char_end=c.char_end)
            for page in pages
            for c in chunk_page(page.page_number, page.text, has_text=page.has_text)
        ]
        db.add_all(rows)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return len(rows)
