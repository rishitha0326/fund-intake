"""Background ingestion pipeline (Part 8).

run_pipeline(document_id) chains the Part 3-7 steps and creates draft
transactions and statements:

    extract_text -> classify -> extract_fields -> validate -> match -> index -> create_drafts -> finish

index (Part 12) rebuilds the document's search chunks after match, so each
chunk's header carries the matched fund and investor names.

Each step writes documents.pipeline_step (committed) before it starts, so no
transaction is open while a model is called; each step then writes its results
in its own short transaction (the services.* functions commit).

A stop condition (rejected or needs_review from classification, or a failed
extraction such as a missing cassette) ends the run early: the document keeps
its status, pipeline_stop_reason says why, and its draft rows are removed.
An uncaught exception sets needs_review, pipeline_error (message only, key
redacted) and one open pipeline_error alert. A run never leaves a document in
"processing": a finished run sets needs_review, because nothing posts without
a reviewer (Part 9). Rerunning on the same data gives the same drafts and adds
no alert rows.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

import storage
from drafts import build_drafts
from extraction_text import PageText, extract_pages
from llm_cassette import _API_KEY_RE
from models import Alert, Document, DocumentPage, Statement, Transaction
from parse_extraction import flatten_for_validation
from retrieval.indexing import index_document
import services

log = logging.getLogger(__name__)

STEPS = ("extract_text", "classify", "extract_fields", "validate", "match", "index", "create_drafts", "finish")
PIPELINE_ALERT_TYPES = ("pipeline_error", "draft_not_created")
MAX_ERROR_CHARS = 500
# Alerts about a run itself. Any later run that ends (finished, stopped or failed)
# supersedes them, so an interrupted document that is reprocessed is not left with
# a stale pipeline_interrupted error blocking approval.
RUN_ALERT_TYPES = ("pipeline_error", "pipeline_interrupted")


class Stop(Exception):
    """A step decided the pipeline should end here. str(stop) is the reason."""


class PipelineNotAllowed(Exception):
    """The document cannot be reprocessed (posted, rejected or edited rows; services.review_lock)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _default_session_factory():
    from database import SessionLocal
    return SessionLocal


def session_factory_for(db: Session) -> Callable[[], Session]:
    """Sessions on the same database as db (respects test dependency overrides)."""
    return sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)


def safe_error_message(error: BaseException) -> str:
    """First line of the message with the type name, any API key redacted. No stack trace."""
    text = str(error).strip().splitlines()[0] if str(error).strip() else ""
    message = f"{type(error).__name__}: {text}" if text else type(error).__name__
    return _API_KEY_RE.sub("[redacted]", message)[:MAX_ERROR_CHARS]


# ---- Reading what a step needs ------------------------------------------------

def _pages(db: Session, doc: Document) -> list[PageText]:
    rows = db.scalars(
        select(DocumentPage).where(DocumentPage.document_id == doc.id).order_by(DocumentPage.page_number)
    )
    return [PageText(r.page_number, r.text, r.char_count, r.has_text) for r in rows]


def _pdf_bytes(doc: Document) -> bytes:
    path = storage.absolute_path(doc.storage_path) if doc.storage_path else None
    if path is None or not path.is_file():
        raise services.StoredFileMissing(f"File for document {doc.id} is missing from storage")
    return path.read_bytes()


def _open_alert(db: Session, doc: Document, types: tuple[str, ...]) -> Alert | None:
    return db.scalar(select(Alert).where(
        Alert.document_id == doc.id, Alert.type.in_(types), Alert.resolved_at.is_(None)
    ).order_by(Alert.id).limit(1))


# ---- Steps ----------------------------------------------------------------------

def step_extract_text(db: Session, doc: Document) -> None:
    """Upload already stores the pages (Part 3); this fills them in only if missing."""
    if db.scalar(select(DocumentPage.id).where(DocumentPage.document_id == doc.id).limit(1)) is not None:
        return
    pages = extract_pages(storage.absolute_path(doc.storage_path))
    db.add_all(DocumentPage(document_id=doc.id, page_number=p.page_number, text=p.text,
                            char_count=p.char_count, has_text=p.has_text) for p in pages)
    db.commit()


def _classification_failed(db: Session, doc: Document) -> bool:
    return _open_alert(db, doc, ("classification_failed",)) is not None


def step_classify(db: Session, doc: Document) -> None:
    if doc.doc_type is None or _classification_failed(db, doc):
        previous_type = doc.doc_type
        services.classify_and_record(db, doc, _pages(db, doc), _pdf_bytes(doc))
        if previous_type is not None and doc.doc_type != previous_type and doc.extraction_json is not None:
            services._clear_extraction(db, doc)  # the stored fields belong to the old type
    _check_classification(db, doc)


def _check_classification(db: Session, doc: Document) -> None:
    if doc.status == "rejected":
        raise Stop("rejected by classification: not a supported document type")
    alert = _open_alert(db, doc, services.CLASSIFICATION_ALERT_TYPES)
    if alert is not None:
        raise Stop(f"classification needs review ({alert.type})")
    if doc.doc_type is None:
        raise Stop("not classified")


def step_extract_fields(db: Session, doc: Document) -> None:
    if not services.has_current_extraction(doc):
        services.extract_fields(db, doc, _pages(db, doc), _pdf_bytes(doc))
    _check_extraction(db, doc)


def _check_extraction(db: Session, doc: Document) -> None:
    alert = _open_alert(db, doc, services.EXTRACTION_ALERT_TYPES)
    if alert is not None or not services.has_current_extraction(doc):
        raise Stop("extraction failed: " + (alert.message if alert else "no extraction for the current prompt version"))


def step_validate(db: Session, doc: Document) -> None:
    services.validate_and_record(db, doc)


def _manual_match(doc: Document) -> bool:
    return bool(doc.match_json) and json.loads(doc.match_json).get("method") == "manual"


def step_match(db: Session, doc: Document) -> None:
    if not _manual_match(doc):  # a reviewer's override (Part 7) is never replaced
        services.match_and_record(db, doc)


def step_index(db: Session, doc: Document) -> None:
    """Replace the document's chunks (Part 12), in their own transaction."""
    index_document(doc.id, db)


def _delete_drafts(db: Session, doc: Document) -> None:
    """Remove this document's draft rows (posted rows are never touched). No commit."""
    draft_ids = select(Transaction.id).where(Transaction.document_id == doc.id, Transaction.status == "draft")
    db.execute(update(Alert).where(Alert.transaction_id.in_(draft_ids)).values(transaction_id=None))
    db.execute(delete(Transaction).where(Transaction.document_id == doc.id, Transaction.status == "draft"))
    db.execute(delete(Statement).where(Statement.document_id == doc.id, Statement.status == "draft"))


def step_create_drafts(db: Session, doc: Document) -> None:
    """Replace the document's drafts in one transaction: all new rows or none."""
    if (lock := services.review_lock(db, doc)):  # a reviewer acted while this run was going
        raise Stop(f"refused: document {lock}")
    drafts = build_drafts(doc.doc_type, flatten_for_validation(json.loads(doc.extraction_json)),
                          holding_id=doc.holding_id, round_id=doc.round_id)
    try:
        _delete_drafts(db, doc)
        db.add_all(Transaction(document_id=doc.id, **row) for row in drafts.transactions)
        db.add_all(Statement(document_id=doc.id, **row) for row in drafts.statements)
        db.flush()  # constraint errors surface here, before anything commits
        services._reconcile_alerts(db, doc, ("draft_not_created",), [
            ("draft_not_created", "error", f"{doc.filename}: no draft {reason}.") for reason in drafts.skipped
        ], _now())
        db.commit()
    except BaseException:
        db.rollback()
        raise


def step_finish(db: Session, doc: Document) -> None:
    now = _now()
    services._reconcile_alerts(db, doc, RUN_ALERT_TYPES, [], now)
    doc.status = "needs_review"  # drafts wait for a reviewer; nothing posts here
    doc.pipeline_error = None
    doc.pipeline_stop_reason = None
    doc.pipeline_finished_at = now
    db.commit()


STEP_FUNCTIONS = {
    "extract_text": step_extract_text,
    "classify": step_classify,
    "extract_fields": step_extract_fields,
    "validate": step_validate,
    "match": step_match,
    "index": step_index,
    "create_drafts": step_create_drafts,
    "finish": step_finish,
}


# ---- Outcomes -------------------------------------------------------------------

def _set_step(db: Session, doc: Document, step: str) -> None:
    doc.pipeline_step = step
    db.commit()


def _record_stop(db: Session, doc: Document, reason: str) -> None:
    now = _now()
    if services.review_lock(db, doc) is None:  # reviewed rows are never removed (Part 9)
        _delete_drafts(db, doc)
    services._reconcile_alerts(db, doc, RUN_ALERT_TYPES, [], now)
    if doc.status in ("uploaded", "processing"):  # never left mid-pipeline
        doc.status = "needs_review"
    doc.pipeline_error = None
    doc.pipeline_stop_reason = reason
    doc.pipeline_finished_at = now
    db.commit()
    _index_after_stop(db, doc)


def _index_after_stop(db: Session, doc: Document) -> None:
    """A run that stopped early (classification or extraction needs review) still
    indexes the page text, so the document can be found and quoted; the header
    holds whatever matched (often only the type). Rejected documents are not
    indexed (search skips them anyway). Best effort: never hides the stop."""
    if doc.status == "rejected":
        return
    try:
        index_document(doc.id, db)
    except Exception as error:
        log.warning("index after stop failed for document %s: %s", doc.id, type(error).__name__)


def _record_error(db: Session, document_id: int, error: BaseException) -> None:
    db.rollback()
    doc = db.get(Document, document_id)
    if doc is None:
        return
    message = safe_error_message(error)
    doc.status = "needs_review"
    doc.pipeline_error = message
    doc.pipeline_stop_reason = None
    doc.pipeline_finished_at = _now()
    services._reconcile_alerts(db, doc, RUN_ALERT_TYPES, [(
        "pipeline_error", "error",
        f"{doc.filename}: processing failed at step {doc.pipeline_step} ({message}). "
        f"Retry with POST /documents/{doc.id}/reprocess.",
    )], doc.pipeline_finished_at)
    db.commit()


def _run_steps(db: Session, doc: Document, steps: tuple[str, ...]) -> None:
    if (lock := services.review_lock(db, doc)):  # posted or reviewed rows: touch nothing
        doc.pipeline_stop_reason = f"refused: document {lock}"
        doc.pipeline_finished_at = _now()
        if doc.status in ("uploaded", "processing"):
            doc.status = "needs_review"
        db.commit()
        return
    try:
        for step in steps:
            _set_step(db, doc, step)
            STEP_FUNCTIONS[step](db, doc)
    except Stop as stop:
        db.rollback()
        _record_stop(db, doc, str(stop))
    except Exception as error:
        log.warning("pipeline failed for document %s at %s: %s", doc.id, doc.pipeline_step, type(error).__name__)
        _record_error(db, doc.id, error)


def run_pipeline(document_id: int, session_factory: Callable[[], Session] | None = None) -> None:
    """Run every step for one document. Never raises: failures are recorded on the document."""
    factory = session_factory or _default_session_factory()
    with factory() as db:
        try:
            doc = db.get(Document, document_id)
            if doc is None:
                log.warning("pipeline: document %s not found", document_id)
                return
            doc.pipeline_error = None
            doc.pipeline_stop_reason = None
            doc.pipeline_finished_at = None
            db.commit()
            _run_steps(db, doc, STEPS)
        except Exception:  # recording the outcome itself failed (database gone)
            log.exception("pipeline could not record its outcome for document %s", document_id)


def finalize(db: Session, doc: Document) -> None:
    """After a manual step (POST classify/extract/validate/match/override): apply
    the pipeline's stop checks, then reindex, refresh drafts and finish as the pipeline
    would, so chunk headers and drafts follow the latest match and the document never stays in processing."""
    try:
        _check_classification(db, doc)
        _check_extraction(db, doc)
    except Stop as stop:
        _record_stop(db, doc, str(stop))
        return
    _run_steps(db, doc, ("index", "create_drafts", "finish"))


def check_can_reprocess(db: Session, doc: Document) -> None:
    if (lock := services.review_lock(db, doc)):
        raise PipelineNotAllowed(f"Document {doc.id} {lock} and cannot be reprocessed.")


def queue(db: Session, doc: Document) -> None:
    """Mark a document as waiting for a pipeline run (before scheduling it)."""
    doc.pipeline_step = "queued"
    doc.pipeline_error = None
    doc.pipeline_stop_reason = None
    doc.pipeline_finished_at = None
    db.commit()
