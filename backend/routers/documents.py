from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import Integer, func, select
from sqlalchemy.orm import Session

import json

import config
import storage
from database import get_db
from models import Alert, Document, DocumentPage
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
    }


def _get_or_404(db: Session, model, id_: int):
    obj = db.get(model, id_)
    if obj is None:
        raise HTTPException(404, f"{model.__name__} {id_} not found")
    return obj


@router.post("/documents", status_code=201)
async def upload_document(file: UploadFile = File(...), db: Session = Depends(get_db)):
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
    return {
        "id": result.document_id,
        "status": "created",
        "filename": filename,
        "sha256": result.sha256,
        "page_count": result.page_count,
        "document_status": result.document_status,
    }


@router.post("/documents/{document_id}/classify")
def classify_existing_document(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        reclassify_document(db, doc)
    except ReclassifyNotAllowed as e:
        raise HTTPException(409, str(e))
    except StoredFileMissing as e:
        raise HTTPException(404, str(e))
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, **_classification(doc)}


@router.post("/documents/{document_id}/extract")
def extract_existing(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        ran = extract_existing_document(db, doc)
    except ExtractNotAllowed as e:
        raise HTTPException(409, str(e))
    except StoredFileMissing as e:
        raise HTTPException(404, str(e))
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, "skipped": not ran, **_extraction(doc)}


@router.post("/documents/{document_id}/validate")
def validate_existing(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        validate_existing_document(db, doc)
    except ValidateNotAllowed as e:
        raise HTTPException(409, str(e))
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, **_validation(doc)}


@router.get("/documents/{document_id}/validation")
def get_validation(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    if doc.validation_json is None:
        raise HTTPException(404, f"Document {document_id} has not been validated")
    return {"id": doc.id, "status": doc.status, **_validation(doc)}


@router.post("/documents/{document_id}/match")
def match_existing(document_id: int, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        match_existing_document(db, doc)
    except MatchNotAllowed as e:
        raise HTTPException(409, str(e))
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


@router.post("/documents/{document_id}/match/override")
def override_document_match(document_id: int, body: MatchOverride, db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    try:
        override_match(db, doc, fund_id=body.fund_id, investor_id=body.investor_id, round_id=body.round_id)
    except MatchNotAllowed as e:
        raise HTTPException(409, str(e))
    except OverrideInvalid as e:
        raise HTTPException(422, str(e))
    return {"id": doc.id, "status": doc.status, "doc_type": doc.doc_type, **_match(doc)}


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
    return FileResponse(path, media_type="application/pdf", filename=doc.filename)


@router.get("/alerts")
def list_alerts(db: Session = Depends(get_db)):
    alerts = db.scalars(
        select(Alert).where(Alert.resolved_at.is_(None)).order_by(Alert.created_at.desc(), Alert.id.desc())
    )
    return [_alert(a) for a in alerts]


@router.post("/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: int, db: Session = Depends(get_db)):
    alert = _get_or_404(db, Alert, alert_id)
    if alert.resolved_at is None:
        alert.resolved_at = datetime.now(timezone.utc)
        db.commit()
    return _alert(alert)
