"""Document intake: validate, de-duplicate by SHA-256, store, record, classify, extract, validate fields, match entities."""
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import config
import extractor
import llm
import usage
import storage
from classifier import SUPPORTED_TYPES, ClassificationResult, classify_document, decide_status
from extraction_text import PageText, extract_pages
from matching.orchestrator import MATCHING_ALERT_TYPES, MatchReport, alert_for, match_document
from matching.rounds import ROUND_TYPES
from models import (Alert, Document, DocumentPage, Fund, Holding, Investor, Round, Statement, Transaction,
                    TransactionEdit)
from parse_extraction import flatten_for_storage, flatten_for_validation
from uploads import validate_pdf
from validation import ValidationReport, all_codes, validate_extraction

log = logging.getLogger(__name__)

# Alerts written by classification. A rerun resolves the open ones it replaces.
CLASSIFICATION_ALERT_TYPES = ("unsupported_document", "low_confidence_classification", "classification_failed")
RECLASSIFY_STATUSES = ("needs_review", "rejected")


class PdfTextError(Exception):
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
    PdfTextError if its text cannot be read (nothing is stored in that case)."""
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
        # Classification, extraction, validation, matching and drafts run later
        # in the background pipeline (pipeline.run_pipeline, Part 8).
        status="uploaded",
        pipeline_step="queued",
        storage_path=stored.storage_path,
        page_count=page_count,
    )
    try:
        db.add(doc)
        db.flush()  # assigns doc.id; a duplicate-hash race surfaces here
        try:
            pages = extract_pages(storage.absolute_path(stored.storage_path))
        except Exception as e:
            raise PdfTextError(str(e)) from e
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

    # Duplicates returned above, so they never reach the pipeline. Text
    # extraction stays here (no model call) so an unreadable PDF is still a 422.
    return RegisterResult(
        "created", doc.id, sha256=sha, page_count=page_count, document_status=doc.status
    )


# ---- Alerts -------------------------------------------------------------------

def _reconcile_alerts(db: Session, doc: Document, types: tuple[str, ...],
                      wanted: list[tuple[str, str, str]], now: datetime) -> None:
    """Make the open alerts of these types equal `wanted` ((type, severity, message)).

    An open alert that is wanted again stays as it is, so rerunning a step on
    the same data (pipeline reprocess, Part 8) adds no alert rows. Open alerts
    that are no longer wanted are resolved; new ones are added.
    """
    open_alerts = list(db.scalars(
        select(Alert).where(Alert.document_id == doc.id, Alert.type.in_(types), Alert.resolved_at.is_(None))
        .order_by(Alert.id)
    ))
    for type_, severity, message in wanted:
        match = next((a for a in open_alerts
                      if (a.type, a.severity, a.message) == (type_, severity, message)), None)
        if match is not None:
            open_alerts.remove(match)
        else:
            db.add(Alert(type=type_, severity=severity, document_id=doc.id, message=message))
    for alert in open_alerts:
        alert.resolved_at = now


# ---- Classification (Part 4) -----------------------------------------------

def classify_and_record(db: Session, doc: Document, pages: list[PageText], pdf_bytes: bytes) -> None:
    """Classify, then store the status, classification fields and any alert in
    one transaction. A failed model call never loses the document: it goes to
    needs_review with a classification_failed alert so a reviewer can retry."""
    recorder = None
    try:
        recorder = usage.UsageRecorder(llm.get_client(), usage.classify_steps)
        result = classify_document(pages, pdf_bytes, recorder)
    except Exception as e:  # network, API, missing key, or an unexpected SDK error
        log.warning("classification failed for document %s: %s", doc.id, type(e).__name__)
        usage.append_entries(doc, recorder.entries if recorder else [])
        _record_failure(db, doc, e)
        return
    usage.append_entries(doc, recorder.entries)
    _record_result(db, doc, result)


def _record_result(db: Session, doc: Document, result: ClassificationResult) -> None:
    now = datetime.now(timezone.utc)
    status, alert = decide_status(result, config.CLASSIFICATION_THRESHOLD, filename=doc.filename)
    try:
        _reconcile_alerts(db, doc, CLASSIFICATION_ALERT_TYPES,
                          [(alert.type, alert.severity, alert.message)] if alert is not None else [], now)
        doc.status = status
        # doc_type only ever holds a supported type (schema CHECK); "unsupported" is NULL + rejected.
        doc.doc_type = result.doc_type if result.doc_type in SUPPORTED_TYPES else None
        doc.classification_confidence = result.confidence
        doc.classification_reason = result.reason
        doc.classified_by_model = config.CLASSIFIER_MODEL
        doc.classified_at = now
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _record_failure(db: Session, doc: Document, error: Exception) -> None:
    now = datetime.now(timezone.utc)
    detail = str(error) if isinstance(error, llm.MissingAPIKeyError) else type(error).__name__
    try:
        doc.status = "needs_review"
        _reconcile_alerts(db, doc, CLASSIFICATION_ALERT_TYPES, [(
            "classification_failed", "error",
            f"{doc.filename} could not be classified ({detail}). "
            "It was kept for review; retry classification when the service is available.",
        )], now)
        db.commit()
    except BaseException:
        db.rollback()
        raise


class ReclassifyNotAllowed(Exception):
    """The document's state does not allow reclassification."""


class StoredFileMissing(Exception):
    """The document's PDF is not in storage."""


def reclassify_document(db: Session, doc: Document) -> None:
    """Rerun classification for a needs_review or rejected document with no reviewed rows (review_lock)."""
    if doc.status not in RECLASSIFY_STATUSES:
        raise ReclassifyNotAllowed(
            f"Document {doc.id} has status {doc.status!r}; only needs_review or rejected documents can be reclassified."
        )
    if (lock := review_lock(db, doc)):
        raise ReclassifyNotAllowed(f"Document {doc.id} {lock} and cannot be reclassified.")

    path = storage.absolute_path(doc.storage_path) if doc.storage_path else None
    if path is None or not path.is_file():
        raise StoredFileMissing(f"File for document {doc.id} is missing from storage")
    rows = db.scalars(
        select(DocumentPage).where(DocumentPage.document_id == doc.id).order_by(DocumentPage.page_number)
    )
    pages = [PageText(r.page_number, r.text, r.char_count, r.has_text) for r in rows]
    pdf_bytes = path.read_bytes()
    previous_type = doc.doc_type
    classify_and_record(db, doc, pages, pdf_bytes)
    if doc.doc_type != previous_type and doc.extraction_json is not None:
        _clear_extraction(db, doc)  # the stored fields belong to the old type
    if doc.status == "uploaded":
        extract_and_record(db, doc, pages, pdf_bytes)


# ---- Extraction (Part 5) -----------------------------------------------------

EXTRACTION_ALERT_TYPES = ("extraction_failed",)


class ExtractNotAllowed(Exception):
    """The document's state does not allow extraction."""


def review_lock(db: Session, doc: Document) -> str | None:
    """Why the document's rows may no longer be rebuilt, or None.

    Every path that replaces a document's drafts (reclassify, extract, validate,
    match, override, reprocess) calls this first. Posted rows are immutable
    (Part 9). Rejected rows and edited drafts hold a reviewer's decisions and
    the transaction_edits audit trail, which a draft rebuild would delete.
    """
    def exists(q) -> bool:
        return db.scalar(q.limit(1)) is not None

    if exists(select(Transaction.id).where(Transaction.document_id == doc.id, Transaction.status == "posted")):
        return "has posted transactions"
    if exists(select(Statement.id).where(Statement.document_id == doc.id, Statement.status == "posted")):
        return "has posted statements"
    if exists(select(Transaction.id).where(Transaction.document_id == doc.id, Transaction.status == "rejected")) \
            or exists(select(Statement.id).where(Statement.document_id == doc.id, Statement.status == "rejected")):
        return "has rows a reviewer rejected"
    if exists(select(TransactionEdit.id).join(Transaction, TransactionEdit.transaction_id == Transaction.id)
              .where(Transaction.document_id == doc.id)):
        return "has drafts a reviewer edited"
    return None


def _open_alerts(db: Session, doc: Document, types: tuple[str, ...]) -> list[Alert]:
    return list(db.scalars(
        select(Alert).where(Alert.document_id == doc.id, Alert.type.in_(types), Alert.resolved_at.is_(None))
    ))


def _clear_extraction(db: Session, doc: Document) -> None:
    doc.extraction_json = doc.extraction_model = doc.extraction_prompt_version = None
    doc.extracted_at = None
    db.commit()


def has_current_extraction(doc: Document) -> bool:
    return doc.extraction_json is not None and doc.extraction_prompt_version == extractor.EXTRACTION_PROMPT_VERSION


def extract_and_record(db: Session, doc: Document, pages: list[PageText], pdf_bytes: bytes) -> bool:
    """extract_fields, then validation and matching when it ran and succeeded."""
    ran = extract_fields(db, doc, pages, pdf_bytes)
    if ran and has_current_extraction(doc) and not _open_alerts(db, doc, EXTRACTION_ALERT_TYPES):
        validate_and_record(db, doc)
        match_after_validation(db, doc)
    return ran


def extract_fields(db: Session, doc: Document, pages: list[PageText], pdf_bytes: bytes) -> bool:
    """Extract fields with the cassette client (replay by default) and store them.

    Returns False when skipped because extraction_json already exists for the
    current prompt version. Any failure (missing cassette, API error, invalid
    output, unparseable money) keeps the document, sets needs_review and adds an
    extraction_failed alert; the stored file is never touched.
    """
    if has_current_extraction(doc):
        return False
    recorder = None
    try:
        recorder = usage.UsageRecorder(extractor.get_extraction_client(), usage.extract_steps)
        result = extractor.extract_document(doc.doc_type, pages, pdf_bytes, recorder)
        flatten_for_storage(result.extraction)  # money must convert to cents exactly; ValueError otherwise
    except Exception as e:
        log.warning("extraction failed for document %s: %s", doc.id, type(e).__name__)
        usage.append_entries(doc, recorder.entries if recorder else [])
        _record_extraction_failure(db, doc, e)
        return True
    usage.append_entries(doc, recorder.entries)

    now = datetime.now(timezone.utc)
    try:
        had_failure = bool(_open_alerts(db, doc, EXTRACTION_ALERT_TYPES))
        for alert in _open_alerts(db, doc, EXTRACTION_ALERT_TYPES):
            alert.resolved_at = now
        doc.extraction_json = result.extraction.model_dump_json()
        doc.extraction_model = result.model
        doc.extraction_prompt_version = result.prompt_version
        doc.extracted_at = now
        # A retry that fixes the only open problem returns the document to the normal flow.
        if (doc.status == "needs_review" and had_failure
                and not _open_alerts(db, doc, CLASSIFICATION_ALERT_TYPES)):
            doc.status = "uploaded"
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return True


def _record_extraction_failure(db: Session, doc: Document, error: Exception) -> None:
    detail = str(error).splitlines()[0][:300] if str(error) else type(error).__name__
    try:
        doc.status = "needs_review"
        _reconcile_alerts(db, doc, EXTRACTION_ALERT_TYPES, [(  # one open alert per document
            "extraction_failed", "error",
            f"Fields could not be extracted from {doc.filename} ({type(error).__name__}: {detail}). "
            f"It was kept for review; retry with POST /documents/{doc.id}/extract or /reprocess.",
        )], datetime.now(timezone.utc))
        db.commit()
    except BaseException:
        db.rollback()
        raise


def extract_existing_document(db: Session, doc: Document) -> bool:
    """POST /documents/{id}/extract. Returns False if skipped (already extracted for this prompt version)."""
    if (lock := review_lock(db, doc)):
        raise ExtractNotAllowed(f"Document {doc.id} {lock} and cannot be re-extracted.")
    # doc_type is NULL until classification finishes, so this also refuses a
    # document that is still being classified. status "processing" with a type
    # means validated and waiting for matching (Part 6), which may be re-extracted.
    if doc.doc_type is None or doc.status == "rejected":
        raise ExtractNotAllowed(
            f"Document {doc.id} has status {doc.status!r} and type {doc.doc_type!r}; "
            "only classified, supported documents can be extracted."
        )
    path = storage.absolute_path(doc.storage_path) if doc.storage_path else None
    if path is None or not path.is_file():
        raise StoredFileMissing(f"File for document {doc.id} is missing from storage")
    rows = db.scalars(
        select(DocumentPage).where(DocumentPage.document_id == doc.id).order_by(DocumentPage.page_number)
    )
    pages = [PageText(r.page_number, r.text, r.char_count, r.has_text) for r in rows]
    return extract_and_record(db, doc, pages, path.read_bytes())


# ---- Validation (Part 6) -----------------------------------------------------

class ValidateNotAllowed(Exception):
    """The document's state does not allow validation."""


def validation_alert_types() -> tuple[str, ...]:
    return tuple(all_codes())


def _alert_message(doc: Document, finding) -> str:
    where = f"{finding.field}: " if finding.field else ""
    return f"{doc.filename}: {where}{finding.message}"


def validate_and_record(db: Session, doc: Document) -> ValidationReport:
    """Validate the stored extraction and record the report, one alert per
    finding and the new status in one transaction.

    Open validation alerts from an earlier run are resolved first. Status is
    needs_review on any error, otherwise processing (ready for matching). An
    open classification or extraction alert keeps the document in needs_review:
    a clean validation does not clear a review someone else asked for.
    """
    report = validate_extraction(
        doc.doc_type, flatten_for_validation(json.loads(doc.extraction_json)), doc.page_count, config
    )
    now = datetime.now(timezone.utc)
    try:
        _reconcile_alerts(db, doc, validation_alert_types(), [
            (finding.code, finding.severity.value, _alert_message(doc, finding)) for finding in report.findings
        ], now)
        doc.validation_json = json.dumps(report.to_dict())
        doc.validated_at = now
        blocked = bool(_open_alerts(db, doc, CLASSIFICATION_ALERT_TYPES + EXTRACTION_ALERT_TYPES))
        doc.status = "needs_review" if report.has_errors or blocked else "processing"
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return report


def validate_existing_document(db: Session, doc: Document) -> ValidationReport:
    """POST /documents/{id}/validate: rerun validation on the stored extraction."""
    if (lock := review_lock(db, doc)):
        raise ValidateNotAllowed(f"Document {doc.id} {lock} and cannot be revalidated.")
    if doc.doc_type is None or doc.extraction_json is None:
        raise ValidateNotAllowed(f"Document {doc.id} has no stored extraction to validate.")
    report = validate_and_record(db, doc)
    # Matching decides the final status (validation alone would set processing
    # over open matching alerts), so it reruns after every validation.
    match_after_validation(db, doc)
    return report


# ---- Matching (Part 7) -------------------------------------------------------

class MatchNotAllowed(Exception):
    """The document's state does not allow (re-)matching or an override."""


class OverrideInvalid(Exception):
    """An override names an id that does not exist or does not fit the document."""


def _blocked_before_matching(db: Session, doc: Document) -> bool:
    """An open classification or extraction alert, or a validation error, keeps
    the document in needs_review whatever matching finds."""
    if _open_alerts(db, doc, CLASSIFICATION_ALERT_TYPES + EXTRACTION_ALERT_TYPES):
        return True
    report = json.loads(doc.validation_json) if doc.validation_json else None
    return bool(report and report.get("has_errors"))


def _matching_alert_message(doc: Document, step: str, result) -> str:
    extracted = f"extracted {step} {result.query!r}" if result.query else f"no {step} value was extracted"
    parts = [f"{doc.filename}: {extracted}."]
    if result.note:
        parts.append(result.note)
    if result.candidates:
        parts.append("Candidates: " + "; ".join(
            f"{c.label} (id {c.id}, score {c.score * 100:.0f})" for c in result.candidates) + ".")
    return " ".join(parts)


def _resolve_matching_alerts(db: Session, doc: Document, now: datetime) -> None:
    for alert in _open_alerts(db, doc, MATCHING_ALERT_TYPES):
        alert.resolved_at = now


def match_and_record(db: Session, doc: Document) -> MatchReport:
    """Run match_document and store the report, document ids, one alert per
    unresolved step and the status in one transaction (a created round too).

    Open matching alerts from an earlier run are resolved first, so a rerun
    never duplicates them. Status: processing when everything matched and
    nothing upstream blocks; needs_review otherwise.
    """
    extraction = flatten_for_validation(json.loads(doc.extraction_json))
    try:
        report = match_document(doc, extraction, db)
        now = report.matched_at
        wanted = []
        for step, result in report.unresolved:
            alert_type, severity = alert_for(step, result)
            wanted.append((alert_type, severity, _matching_alert_message(doc, step, result)))
        _reconcile_alerts(db, doc, MATCHING_ALERT_TYPES, wanted, now)
        doc.fund_id = report.entity_id("fund")
        doc.holding_id = report.entity_id("holding")
        doc.round_id = report.entity_id("round")
        doc.match_json = json.dumps(report.to_dict())
        doc.matched_at = now
        doc.status = "processing" if report.fully_matched and not _blocked_before_matching(db, doc) \
            else "needs_review"
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return report


def match_after_validation(db: Session, doc: Document) -> MatchReport | None:
    """Pipeline hook: match when the document is not rejected and has an extraction."""
    if doc.status == "rejected" or doc.doc_type is None or doc.extraction_json is None:
        return None
    return match_and_record(db, doc)


def _check_can_match(db: Session, doc: Document, action: str) -> None:
    if (lock := review_lock(db, doc)):
        raise MatchNotAllowed(f"Document {doc.id} {lock} and cannot be {action}.")
    if doc.status == "rejected" or doc.doc_type is None or doc.extraction_json is None:
        raise MatchNotAllowed(
            f"Document {doc.id} has status {doc.status!r} and no usable extraction; it cannot be {action}.")


def match_existing_document(db: Session, doc: Document) -> MatchReport:
    """POST /documents/{id}/match."""
    _check_can_match(db, doc, "re-matched")
    return match_and_record(db, doc)


def _investor_of(db: Session, doc: Document) -> int | None:
    if doc.holding_id is not None:
        holding = db.get(Holding, doc.holding_id)
        if holding is not None:
            return holding.investor_id
    if doc.match_json:
        return json.loads(doc.match_json).get("investor_id")
    return None


def override_match(db: Session, doc: Document, fund_id: int | None = None,
                   investor_id: int | None = None, round_id: int | None = None) -> dict:
    """POST /documents/{id}/match/override: a reviewer's explicit choice.

    Ids not given keep the current match. The holding is looked up from the
    resulting fund and investor. Open matching alerts are resolved; if the
    holding still does not resolve, one holding_not_found alert says so and
    the document stays in needs_review.
    """
    _check_can_match(db, doc, "overridden")
    fund_id = fund_id if fund_id is not None else doc.fund_id
    investor_id = investor_id if investor_id is not None else _investor_of(db, doc)
    round_id = round_id if round_id is not None else doc.round_id

    if fund_id is not None and db.get(Fund, fund_id) is None:
        raise OverrideInvalid(f"Fund {fund_id} does not exist.")
    if investor_id is not None and db.get(Investor, investor_id) is None:
        raise OverrideInvalid(f"Investor {investor_id} does not exist.")
    if round_id is not None:
        rnd = db.get(Round, round_id)
        if rnd is None:
            raise OverrideInvalid(f"Round {round_id} does not exist.")
        if rnd.fund_id != fund_id or rnd.round_type != doc.doc_type:
            raise OverrideInvalid(
                f"Round {round_id} is a {rnd.round_type} round of fund {rnd.fund_id}; "
                f"this document is a {doc.doc_type} for fund {fund_id}.")

    holding = None
    if fund_id is not None and investor_id is not None:
        holding = db.scalar(select(Holding).where(Holding.investor_id == investor_id, Holding.fund_id == fund_id))
    # Capital calls and distributions also need a round: Part 8 links their
    # transactions to it, so without one the document stays in needs_review.
    needs_round = doc.doc_type in ROUND_TYPES
    resolved = holding is not None and (round_id is not None or not needs_round)
    now = datetime.now(timezone.utc)
    previous = json.loads(doc.match_json) if doc.match_json else None
    record = {
        "method": "manual",
        "doc_type": doc.doc_type,
        "fully_matched": resolved,
        "round_created": False,
        "fund_id": fund_id,
        "investor_id": investor_id,
        "holding_id": holding.id if holding else None,
        "round_id": round_id,
        "matched_at": now.isoformat(),
        # The automatic report this override replaced, kept for the audit trail.
        "previous": previous if not previous or previous.get("method") != "manual" else previous.get("previous"),
    }
    try:
        _resolve_matching_alerts(db, doc, now)
        doc.fund_id = fund_id
        doc.holding_id = record["holding_id"]
        doc.round_id = round_id
        doc.match_json = json.dumps(record)
        doc.matched_at = now
        if holding is None:
            db.add(Alert(type="holding_not_found", severity="warning", document_id=doc.id,
                         message=(f"{doc.filename}: manual match to fund {fund_id} and investor {investor_id} "
                                  "has no holding.")))
        if needs_round and round_id is None:
            db.add(Alert(type="round_unmatched", severity="warning", document_id=doc.id,
                         message=(f"{doc.filename}: manual match has no round; a {doc.doc_type} needs one. "
                                  "Override again with a round_id.")))
        doc.status = "processing" if resolved and not _blocked_before_matching(db, doc) else "needs_review"
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return record
