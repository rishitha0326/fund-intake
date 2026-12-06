"""Document intake: validate, de-duplicate by SHA-256, store, record, classify."""
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import config
import llm
import storage
from classifier import SUPPORTED_TYPES, ClassificationResult, classify_document, decide_status
from extraction_text import PageText, extract_pages
from models import Alert, Document, DocumentPage, Transaction
from uploads import validate_pdf

log = logging.getLogger(__name__)

# Alerts written by classification. A rerun resolves the open ones it replaces.
CLASSIFICATION_ALERT_TYPES = ("unsupported_document", "low_confidence_classification", "classification_failed")
RECLASSIFY_STATUSES = ("needs_review", "rejected")


class ExtractionError(Exception):
    """The PDF passed validation but its text could not be extracted."""


@dataclass(frozen=True)
class RegisterResult:
    status: Literal["created", "duplicate"]
    document_id: int
    alert_id: int | None = None
    sha256: str | None = None
    page_count: int | None = None
    document_status: str | None = None


def find_document_by_sha(db: Session, sha: str) -> Document | None:
    return db.scalar(select(Document).where(Document.sha256 == sha))


def _duplicate(db: Session, existing: Document, filename: str) -> RegisterResult:
    uploaded = existing.created_at.strftime("%Y-%m-%d") if existing.created_at else "unknown date"
    alert = Alert(
        type="duplicate_document",
        severity="warning",
        document_id=existing.id,
        message=(
            f"{filename} is an exact duplicate of document {existing.id} "
            f"({existing.filename}), uploaded {uploaded}. It was not imported."
        ),
    )
    db.add(alert)
    db.commit()
    return RegisterResult("duplicate", existing.id, alert_id=alert.id, sha256=existing.sha256)


def register_document(file_bytes: bytes, filename: str, db: Session) -> RegisterResult:
    """Raises uploads.ValidationError if the file is not an acceptable PDF, or
    ExtractionError if its text cannot be read (nothing is stored in that case)."""
    page_count = validate_pdf(file_bytes)
    sha = storage.sha256_hex(file_bytes)

    # Lookup and insert share one transaction (the session's), committed once.
    existing = find_document_by_sha(db, sha)
    if existing is not None:
        return _duplicate(db, existing, filename)

    stored = storage.save_upload(file_bytes)
    doc = Document(
        sha256=sha,
        filename=filename,
        # "processing" until classification below sets the real status. The
        # model call happens after this commit so no write lock is held during it.
        status="processing",
        storage_path=stored.storage_path,
        page_count=page_count,
    )
    try:
        db.add(doc)
        db.flush()  # assigns doc.id; a duplicate-hash race surfaces here
        try:
            pages = extract_pages(storage.absolute_path(stored.storage_path))
        except Exception as e:
            raise ExtractionError(str(e)) from e
        db.add_all(
            DocumentPage(
                document_id=doc.id,
                page_number=p.page_number,
                text=p.text,
                char_count=p.char_count,
                has_text=p.has_text,
            )
            for p in pages
        )
        db.commit()  # document and its pages land together or not at all
    except IntegrityError:
        # Another upload of the same bytes won the race. The unique constraint
        # decides; the file on disk is identical, so it stays for the winner.
        db.rollback()
        winner = find_document_by_sha(db, sha)
        if winner is None:  # the IntegrityError was something else
            raise
        return _duplicate(db, winner, filename)
    except BaseException:
        db.rollback()
        if stored.created:
            storage.delete_file(stored.storage_path)
        raise

    # Duplicates returned above, so they never reach the classifier.
    classify_and_record(db, doc, pages, file_bytes)
    return RegisterResult(
        "created", doc.id, sha256=sha, page_count=page_count, document_status=doc.status
    )


# ---- Classification (Part 4) -----------------------------------------------

def classify_and_record(db: Session, doc: Document, pages: list[PageText], pdf_bytes: bytes) -> None:
    """Classify, then store the status, classification fields and any alert in
    one transaction. A failed model call never loses the document: it goes to
    needs_review with a classification_failed alert so a reviewer can retry."""
    try:
        result = classify_document(pages, pdf_bytes, llm.get_client())
    except Exception as e:  # network, API, missing key, or an unexpected SDK error
        log.warning("classification failed for document %s: %s", doc.id, type(e).__name__)
        _record_failure(db, doc, e)
        return
    _record_result(db, doc, result)


def _resolve_open_classification_alerts(db: Session, doc: Document, now: datetime) -> None:
    db.execute(
        update(Alert)
        .where(
            Alert.document_id == doc.id,
            Alert.type.in_(CLASSIFICATION_ALERT_TYPES),
            Alert.resolved_at.is_(None),
        )
        .values(resolved_at=now)
    )


def _record_result(db: Session, doc: Document, result: ClassificationResult) -> None:
    now = datetime.now(timezone.utc)
    status, alert = decide_status(result, config.CLASSIFICATION_THRESHOLD, filename=doc.filename)
    try:
        _resolve_open_classification_alerts(db, doc, now)
        doc.status = status
        # doc_type only ever holds a supported type (schema CHECK); "unsupported" is NULL + rejected.
        doc.doc_type = result.doc_type if result.doc_type in SUPPORTED_TYPES else None
        doc.classification_confidence = result.confidence
        doc.classification_reason = result.reason
        doc.classified_by_model = config.CLASSIFIER_MODEL
        doc.classified_at = now
        if alert is not None:
            db.add(Alert(type=alert.type, severity=alert.severity, document_id=doc.id, message=alert.message))
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _record_failure(db: Session, doc: Document, error: Exception) -> None:
    now = datetime.now(timezone.utc)
    detail = str(error) if isinstance(error, llm.MissingAPIKeyError) else type(error).__name__
    try:
        _resolve_open_classification_alerts(db, doc, now)
        doc.status = "needs_review"
        db.add(
            Alert(
                type="classification_failed",
                severity="error",
                document_id=doc.id,
                message=(
                    f"{doc.filename} could not be classified ({detail}). "
                    "It was kept for review; retry classification when the service is available."
                ),
            )
        )
        db.commit()
    except BaseException:
        db.rollback()
        raise


class ReclassifyNotAllowed(Exception):
    """The document's state does not allow reclassification."""


class StoredFileMissing(Exception):
    """The document's PDF is not in storage."""


def reclassify_document(db: Session, doc: Document) -> None:
    """Rerun classification for a needs_review or rejected document with no posted transactions."""
    if doc.status not in RECLASSIFY_STATUSES:
        raise ReclassifyNotAllowed(
            f"Document {doc.id} has status {doc.status!r}; only needs_review or rejected documents can be reclassified."
        )
    posted = db.scalar(
        select(Transaction.id).where(Transaction.document_id == doc.id, Transaction.status == "posted").limit(1)
    )
    if posted is not None:
        raise ReclassifyNotAllowed(f"Document {doc.id} has posted transactions and cannot be reclassified.")

    path = storage.absolute_path(doc.storage_path) if doc.storage_path else None
    if path is None or not path.is_file():
        raise StoredFileMissing(f"File for document {doc.id} is missing from storage")
    rows = db.scalars(
        select(DocumentPage).where(DocumentPage.document_id == doc.id).order_by(DocumentPage.page_number)
    )
    pages = [PageText(r.page_number, r.text, r.char_count, r.has_text) for r in rows]
    classify_and_record(db, doc, pages, path.read_bytes())
