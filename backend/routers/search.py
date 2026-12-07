"""Part 12: search and index endpoints."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import get_db
from routers.deps import RequireReviewer
from models import DOC_TYPES, Chunk, Document
from retrieval.indexing import index_document
from retrieval.search import DEFAULT_LIMIT, SearchFilters, sanitize_query, search_chunks

router = APIRouter()


def _date(name: str, value: str | None) -> date | None:
    if value is None or value == "":
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, f"{name} must be an ISO date (YYYY-MM-DD), got {value!r}")


@router.get("/search")
def search(q: str = "", fund_id: int | None = None, holding_id: int | None = None,
           investor_id: int | None = None, doc_type: str | None = None,
           date_from: str | None = None, date_to: str | None = None,
           posted_only: bool = False, limit: int = Query(DEFAULT_LIMIT, ge=1),
           db: Session = Depends(get_db)):
    """Keyword search over document chunks. limit above 25 is capped at 25."""
    if doc_type is not None and doc_type not in DOC_TYPES:
        raise HTTPException(422, f"Unknown doc_type {doc_type!r}; expected one of {', '.join(DOC_TYPES)}")
    filters = SearchFilters(
        fund_id=fund_id, holding_id=holding_id, investor_id=investor_id, doc_type=doc_type,
        date_from=_date("date_from", date_from), date_to=_date("date_to", date_to), posted_only=posted_only,
    )
    hits = search_chunks(q, filters, limit=limit, db=db)
    return {"query": sanitize_query(q), "hits": [h.to_dict() for h in hits]}


@router.post("/documents/{document_id}/index", dependencies=RequireReviewer)
def reindex_document(document_id: int, db: Session = Depends(get_db)):
    """Rebuild the document's chunks. Allowed in any status: the index never
    touches the ledger."""
    try:
        count = index_document(document_id, db)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"document_id": document_id, "chunks": count}


@router.get("/documents/{document_id}/chunks")
def list_chunks(document_id: int, db: Session = Depends(get_db)):
    if db.get(Document, document_id) is None:
        raise HTTPException(404, f"Document {document_id} not found")
    rows = db.scalars(select(Chunk).where(Chunk.document_id == document_id)
                      .order_by(Chunk.page_number, Chunk.chunk_index))
    return [
        {"id": c.id, "document_id": c.document_id, "page_number": c.page_number, "chunk_index": c.chunk_index,
         "char_start": c.char_start, "char_end": c.char_end, "header": c.header, "text": c.text}
        for c in rows
    ]
