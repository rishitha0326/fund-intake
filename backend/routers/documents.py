from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import Integer, func, select
from sqlalchemy.orm import Session

import json

import config
import pipeline
import storage
from database import get_db
from routers.deps import RequireReviewer, Reviewer
from models import SEVERITIES, TXN_STATUSES, TXN_TYPES, Alert, Document, DocumentPage, Statement, Transaction
from money import from_cents
from pydantic import BaseModel

from services import (
    ExtractNotAllowed,
    MatchNotAllowed,
    OverrideInvalid,
    PdfTextError,
    ReclassifyNotAllowed,
    StoredFileMissing,
    ValidateNotAllowed,
    extract_existing_document,
    match_existing_document,
    override_match,
    reclassify_document,
    validate_existing_document,
    register_document,
)
from uploads import ValidationError

router = APIRouter()


def _doc_summary(d: Document) -> dict:
    return {
        "id": d.id,
        "filename": d.filename,
        "status": d.status,
        "doc_type": d.doc_type,
        "created_at": d.created_at,
    }


def _doc_detail(d: Document) -> dict:
    return _doc_summary(d) | {
        "sha256": d.sha256,
        "page_count": d.page_count,
        "storage_path": d.storage_path,
        **_classification(d),
        **_extraction(d),
        **_validation(d),
        **_match(d),
        **_pipeline(d),
        "updated_at": d.updated_at,
    }


def _classification(d: Document) -> dict:
    return {
        "classification_confidence": d.classification_confidence,
        "classification_reason": d.classification_reason,
        "classified_by_model": d.classified_by_model,
        "classified_at": d.classified_at,
    }


def _extraction(d: Document) -> dict:
    return {
        "extraction": json.loads(d.extraction_json) if d.extraction_json else None,
        "extraction_model": d.extraction_model,
        "extraction_prompt_version": d.extraction_prompt_version,
        "extracted_at": d.extracted_at,
    }


def _validation(d: Document) -> dict:
    return {
        "validation": json.loads(d.validation_json) if d.validation_json else None,
        "validated_at": d.validated_at,
    }


def _match(d: Document) -> dict:
    return {
        "fund_id": d.fund_id,
        "holding_id": d.holding_id,
        "round_id": d.round_id,
        "match": json.loads(d.match_json) if d.match_json else None,
        "matched_at": d.matched_at,
    }


def _pipeline(d: Document) -> dict:
    return {
        "pipeline_step": d.pipeline_step,
        "pipeline_error": d.pipeline_error,
        "pipeline_stop_reason": d.pipeline_stop_reason,
        "pipeline_finished_at": d.pipeline_finished_at,
    }


def _money(cents: int | None) -> str | None:
    return None if cents is None else str(from_cents(cents))


def _transaction(t: Transaction) -> dict:
    return {
        "id": t.id,
        "document_id": t.document_id,
        "holding_id": t.holding_id,
        "round_id": t.round_id,
        "type": t.type,
        "amount_cents": t.amount_cents,
        "amount": _money(t.amount_cents),
        "effective_date": t.effective_date,
        "status": t.status,
        "confidence": t.confidence,
        "source_field": t.source_field,
        "source_page": t.source_page,
        "source_quote": t.source_quote,
        "posted_at": t.posted_at,
        "posted_by": t.posted_by,
        "reviewed_by": t.reviewed_by,
        "rejected_reason": t.rejected_reason,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
    }


def _statement(s: Statement) -> dict:
    return {
        "id": s.id,
        "document_id": s.document_id,
        "holding_id": s.holding_id,
        "as_of_date": s.as_of_date,
        "ending_capital_cents": s.ending_capital_cents,
        "contributions_to_date_cents": s.contributions_to_date_cents,
        "distributions_to_date_cents": s.distributions_to_date_cents,
        "ending_capital": _money(s.ending_capital_cents),
        "contributions_to_date": _money(s.contributions_to_date_cents),
        "distributions_to_date": _money(s.distributions_to_date_cents),
        "status": s.status,
        "posted_at": s.posted_at,
        "posted_by": s.posted_by,
        "reviewed_by": s.reviewed_by,
        "rejected_reason": s.rejected_reason,
        "created_at": s.created_at,
    }


def _alert(a: Alert) -> dict:
    return {
        "id": a.id,
        "type": a.type,
        "severity": a.severity,
        "document_id": a.document_id,
        "transaction_id": a.transaction_id,
        "message": a.message,
        "created_at": a.created_at,
        "resolved_at": a.resolved_at,
        "resolved_by": a.resolved_by,
    }


def _get_or_404(db: Session, model, id_: int):
    obj = db.get(model, id_)
    if obj is None:
        raise HTTPException(404, f"{model.__name__} {id_} not found")
    return obj


@router.post("/documents", status_code=202, dependencies=RequireReviewer)
async def upload_document(background_tasks: BackgroundTasks, file: UploadFile = File(...),
                          db: Session = Depends(get_db)):
    # Read one byte past the limit so oversize files are rejected without reading them whole.
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    filename = file.filename or "upload.pdf"
    try:
        result = register_document(data, filename, db)
    except ValidationError as e:
        return JSONResponse(status_code=422, content={"detail": str(e)})
    except PdfTextError:
        return JSONResponse(status_code=422, content={"detail": "Could not read this PDF"})

    if result.status == "duplicate":
        return JSONResponse(
            status_code=409,
            content={
                "status": "duplicate",
                "existing_document_id": result.document_id,
                "alert_id": result.alert_id,
            },
        )
    # Classification, extraction, validation, matching and drafts run after the
    # response is sent (Part 8). Poll GET /documents/{id} for pipeline_step.
    background_tasks.add_task(pipeline.run_pipeline, result.document_id, pipeline.session_factory_for(db))
    return {
        "id": result.document_id,
        "status": "created",
        "filename": filename,
        "sha256": result.sha256,
        "page_count": result.page_count,
        "document_status": result.document_status,
    }


@router.post("/documents/{document_id}/classify", dependencies=RequireReviewer)
def classify_existing_document(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        reclassify_document(db, doc)
    except ReclassifyNotAllowed as e:
        raise HTTPException(409, str(e))
    except StoredFileMissing as e:
        raise HTTPException(404, str(e))
    pipeline.finalize(db, doc)
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, **_classification(doc)}


@router.post("/documents/{document_id}/extract", dependencies=RequireReviewer)
def extract_existing(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        ran = extract_existing_document(db, doc)
    except ExtractNotAllowed as e:
        raise HTTPException(409, str(e))
    except StoredFileMissing as e:
        raise HTTPException(404, str(e))
    pipeline.finalize(db, doc)
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, "skipped": not ran, **_extraction(doc)}


@router.post("/documents/{document_id}/validate", dependencies=RequireReviewer)
def validate_existing(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        validate_existing_document(db, doc)
    except ValidateNotAllowed as e:
        raise HTTPException(409, str(e))
    pipeline.finalize(db, doc)
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, **_validation(doc)}


@router.get("/documents/{document_id}/validation")
def get_validation(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    if doc.validation_json is None:
        raise HTTPException(404, f"Document {document_id} has not been validated")
    return {"id": doc.id, "status": doc.status, **_validation(doc)}


@router.post("/documents/{document_id}/match", dependencies=RequireReviewer)
def match_existing(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        match_existing_document(db, doc)
    except MatchNotAllowed as e:
        raise HTTPException(409, str(e))
    pipeline.finalize(db, doc)
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, **_match(doc)}


@router.get("/documents/{document_id}/match")
def get_match(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    if doc.match_json is None:
        raise HTTPException(404, f"Document {document_id} has not been matched")
    return {"id": doc.id, "status": doc.status, **_match(doc)}


class MatchOverride(BaseModel):
    fund_id: int | None = None
    investor_id: int | None = None
    round_id: int | None = None


@router.post("/documents/{document_id}/match/override", dependencies=RequireReviewer)
def override_document_match(document_id: int, body: MatchOverride, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        override_match(db, doc, fund_id=body.fund_id, investor_id=body.investor_id, round_id=body.round_id)
    except MatchNotAllowed as e:
        raise HTTPException(409, str(e))
    except OverrideInvalid as e:
        raise HTTPException(422, str(e))
    pipeline.finalize(db, doc)
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, **_match(doc)}


@router.post("/documents/{document_id}/reprocess", status_code=202, dependencies=RequireReviewer)
def reprocess_document(document_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Rerun the whole pipeline in the background. 409 if anything is posted."""
    doc = _get_or_404(db, Document, document_id)
    try:
        pipeline.check_can_reprocess(db, doc)
    except pipeline.PipelineNotAllowed as e:
        raise HTTPException(409, str(e))
    pipeline.queue(db, doc)
    background_tasks.add_task(pipeline.run_pipeline, doc.id, pipeline.session_factory_for(db))
    return {"id": doc.id, "status": doc.status, **_pipeline(doc)}


@router.get("/documents/{document_id}/transactions")
def list_document_transactions(document_id: int, db: Session = Depends(get_db)):
    """Draft and posted rows built from this document, in the order they were created."""
    _get_or_404(db, Document, document_id)
    rows = db.scalars(select(Transaction).where(Transaction.document_id == document_id).order_by(Transaction.id))
    return [_transaction(t) for t in rows]


@router.get("/documents/{document_id}/statements")
def list_document_statements(document_id: int, db: Session = Depends(get_db)):
    _get_or_404(db, Document, document_id)
    rows = db.scalars(select(Statement).where(Statement.document_id == document_id).order_by(Statement.id))
    return [_statement(s) for s in rows]


@router.get("/transactions")
def list_transactions(status: str | None = None, document_id: int | None = None, holding_id: int | None = None,
                      type: str | None = None, db: Session = Depends(get_db)):
    """All transactions, optionally filtered by status, document_id, holding_id and type."""
    if status is not None and status not in TXN_STATUSES:
        raise HTTPException(422, f"status must be one of {', '.join(TXN_STATUSES)}")
    if type is not None and type not in TXN_TYPES:
        raise HTTPException(422, f"type must be one of {', '.join(TXN_TYPES)}")
    q = select(Transaction).order_by(Transaction.document_id, Transaction.id)
    for column, value in ((Transaction.status, status), (Transaction.document_id, document_id),
                          (Transaction.holding_id, holding_id), (Transaction.type, type)):
        if value is not None:
            q = q.where(column == value)
    return [_transaction(t) for t in db.scalars(q)]


@router.get("/documents")
def list_documents(db: Session = Depends(get_db)):
    docs = db.scalars(select(Document).order_by(Document.created_at.desc(), Document.id.desc()))
    return [_doc_summary(d) for d in docs]


@router.get("/documents/{document_id}")
def get_document(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    total, with_text = db.execute(
        select(
            func.count(DocumentPage.id),
            func.coalesce(func.sum(func.cast(DocumentPage.has_text, Integer)), 0),
        ).where(DocumentPage.document_id == document_id)
    ).one()
    return _doc_detail(doc) | {"total_pages": total, "has_text_pages": with_text}


def _page(p: DocumentPage, include_text: bool) -> dict:
    out = {"page_number": p.page_number, "char_count": p.char_count, "has_text": p.has_text}
    if include_text:
        out["text"] = p.text
    return out


@router.get("/documents/{document_id}/pages")
def list_pages(document_id: int, include_text: bool = False, db: Session = Depends(get_db)):
    _get_or_404(db, Document, document_id)
    pages = db.scalars(
        select(DocumentPage).where(DocumentPage.document_id == document_id).order_by(DocumentPage.page_number)
    )
    return [_page(p, include_text) for p in pages]


@router.get("/documents/{document_id}/pages/{page_number}")
def get_page(document_id: int, page_number: int, db: Session = Depends(get_db)):
    _get_or_404(db, Document, document_id)
    page = db.scalar(
        select(DocumentPage).where(
            DocumentPage.document_id == document_id, DocumentPage.page_number == page_number
        )
    )
    if page is None:
        raise HTTPException(404, f"Page {page_number} of document {document_id} not found")
    return _page(page, include_text=True)


@router.get("/documents/{document_id}/file")
def get_document_file(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    path = storage.absolute_path(doc.storage_path) if doc.storage_path else None
    if path is None or not path.is_file():
        raise HTTPException(404, f"File for document {document_id} is missing from storage")
    # inline so the review screen can show it in an iframe (Part 9). The download
    # name is the last part of the stored filename only (Part 15): no "../" in the header.
    download_name = doc.filename.replace("\\", "/").rsplit("/", 1)[-1] or "document.pdf"
    return FileResponse(path, media_type="application/pdf", filename=download_name,
                        content_disposition_type="inline")


@router.get("/alerts")
def list_alerts(severity: str | None = None, type: str | None = None, document_id: int | None = None,
                include_resolved: bool = False, db: Session = Depends(get_db)):
    """Unresolved alerts, newest first. Filters (Part 11): severity, type,
    document_id; include_resolved=true adds resolved ones."""
    if severity is not None and severity not in SEVERITIES:
        raise HTTPException(422, f"severity must be one of {', '.join(SEVERITIES)}")
    q = select(Alert).order_by(Alert.created_at.desc(), Alert.id.desc())
    if not include_resolved:
        q = q.where(Alert.resolved_at.is_(None))
    for column, value in ((Alert.severity, severity), (Alert.type, type), (Alert.document_id, document_id)):
        if value is not None:
            q = q.where(column == value)
    return [_alert(a) for a in db.scalars(q)]


@router.post("/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: int, reviewer: Reviewer, db: Session = Depends(get_db)):
    """Part 11: needs X-Reviewer (same rule as the review endpoints); the name goes
    to resolved_by. Resolving an already resolved alert changes nothing."""
    alert = _get_or_404(db, Alert, alert_id)
    if alert.resolved_at is None:
        alert.resolved_at = datetime.now(timezone.utc)
        alert.resolved_by = reviewer
        db.commit()
    return _alert(alert)
