"""Review and posting endpoints (Part 9). Logic lives in review.py.

Every write endpoint here needs an X-Reviewer header (1 to 80 characters);
the name is stored in reviewed_by, posted_by and transaction_edits.edited_by.
There is no login: this is a local tool.
"""
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

import review
from database import get_db
from models import Alert, Document, DocumentPage, Round, Statement, Transaction, TransactionEdit
from routers.documents import _alert, _doc_summary, _get_or_404, _statement, _transaction

router = APIRouter()

from routers.deps import MAX_REVIEWER_CHARS, Reviewer, reviewer_name  # noqa: E402,F401  (re-exported)


def _raise(e: review.ReviewError):
    raise HTTPException(e.status_code, e.detail)


# ---- Read -----------------------------------------------------------------------------

def _queue_entry(db: Session, doc: Document) -> dict:
    drafts_t, drafts_s = review.draft_counts(db, doc.id)
    open_alerts = db.scalar(select(func.count(Alert.id)).where(
        Alert.document_id == doc.id, Alert.resolved_at.is_(None)))
    errors = len(review.error_alerts(db, doc.id))
    alert_types = sorted(set(db.scalars(select(Alert.type).where(
        Alert.document_id == doc.id, Alert.resolved_at.is_(None)))))
    unassigned = db.scalar(select(func.count(Transaction.id)).where(
        Transaction.document_id == doc.id, Transaction.status == "draft", Transaction.holding_id.is_(None))) + \
        db.scalar(select(func.count(Statement.id)).where(
            Statement.document_id == doc.id, Statement.status == "draft", Statement.holding_id.is_(None)))
    return _doc_summary(doc) | {
        "unresolved_alert_count": open_alerts,
        "unresolved_error_count": errors,
        "draft_transaction_count": drafts_t,
        "draft_statement_count": drafts_s,
        # Approve-all would post every draft: there is at least one, none lacks a
        # holding, and no error alert is open.
        "can_approve_all": (drafts_t + drafts_s) > 0 and errors == 0 and unassigned == 0,
        # Read-only context for the Review page's next-action line (UX pass, after Part 16).
        "unassigned_draft_count": unassigned,
        "open_alert_types": alert_types,
        "pipeline_step": doc.pipeline_step,
        "pipeline_error": doc.pipeline_error,
        "pipeline_stop_reason": doc.pipeline_stop_reason,
        "pipeline_finished_at": doc.pipeline_finished_at,
    }


@router.get("/review/queue")
def review_queue(db: Session = Depends(get_db)):
    """Documents waiting for a reviewer: status needs_review, or any draft row."""
    has_draft_txn = select(Transaction.id).where(Transaction.document_id == Document.id,
                                                 Transaction.status == "draft").exists()
    has_draft_stmt = select(Statement.id).where(Statement.document_id == Document.id,
                                                Statement.status == "draft").exists()
    docs = db.scalars(select(Document).where(or_(Document.status == "needs_review", has_draft_txn, has_draft_stmt))
                      .order_by(Document.created_at.desc(), Document.id.desc()))
    return [_queue_entry(db, d) for d in docs]


@router.get("/documents/{document_id}/review")
def document_review(document_id: int, db: Session = Depends(get_db)):
    """One document with every transaction and statement (any status), its open
    alerts and its page list. Draft rows carry source_page and source_quote."""
    doc = _get_or_404(db, Document, document_id)
    txns = db.scalars(select(Transaction).where(Transaction.document_id == doc.id).order_by(Transaction.id))
    stmts = db.scalars(select(Statement).where(Statement.document_id == doc.id).order_by(Statement.id))
    alerts = db.scalars(select(Alert).where(Alert.document_id == doc.id, Alert.resolved_at.is_(None))
                        .order_by(Alert.id))
    pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == doc.id)
                       .order_by(DocumentPage.page_number))
    return _queue_entry(db, doc) | {
        "fund_id": doc.fund_id,
        "holding_id": doc.holding_id,
        "round_id": doc.round_id,
        "transactions": [_transaction(t) for t in txns],
        "statements": [_statement(s) for s in stmts],
        "alerts": [_alert(a) for a in alerts],
        "pages": [{"page_number": p.page_number, "has_text": p.has_text} for p in pages],
    }


@router.get("/transactions/{transaction_id}/edits")
def transaction_edits(transaction_id: int, db: Session = Depends(get_db)):
    _get_or_404(db, Transaction, transaction_id)
    edits = db.scalars(select(TransactionEdit).where(TransactionEdit.transaction_id == transaction_id)
                       .order_by(TransactionEdit.id))
    return [{"id": e.id, "transaction_id": e.transaction_id, "field": e.field, "old_value": e.old_value,
             "new_value": e.new_value, "edited_by": e.edited_by, "edited_at": e.edited_at} for e in edits]


@router.get("/rounds")
def list_rounds(fund_id: int | None = None, db: Session = Depends(get_db)):
    q = select(Round).order_by(Round.fund_id, Round.round_type, Round.round_number)
    if fund_id is not None:
        q = q.where(Round.fund_id == fund_id)
    return [{"id": r.id, "fund_id": r.fund_id, "round_type": r.round_type, "round_number": r.round_number,
             "notice_date": r.notice_date, "due_date": r.due_date} for r in db.scalars(q)]


# ---- Write ----------------------------------------------------------------------------

class TransactionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: str | None = None
    effective_date: date | None = None
    type: str | None = None
    holding_id: int | None = None
    round_id: int | None = None


@router.patch("/transactions/{transaction_id}")
def patch_transaction(transaction_id: int, body: TransactionPatch, reviewer: Reviewer,
                      db: Session = Depends(get_db)):
    txn = _get_or_404(db, Transaction, transaction_id)
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    try:
        edits = review.edit_transaction(db, txn, changes, reviewer)
    except review.ReviewError as e:
        _raise(e)
    return _transaction(txn) | {"edits": [{"field": e.field, "old_value": e.old_value, "new_value": e.new_value}
                                          for e in edits]}


def _approve(db: Session, row, reviewer: str, serialize):
    try:
        result = review.approve(db, row, reviewer)
    except review.ReviewError as e:
        _raise(e)
    return serialize(result.row) | {"already_posted": result.already_posted}


@router.post("/transactions/{transaction_id}/approve")
def approve_transaction(transaction_id: int, reviewer: Reviewer, db: Session = Depends(get_db)):
    return _approve(db, _get_or_404(db, Transaction, transaction_id), reviewer, _transaction)


@router.post("/statements/{statement_id}/approve")
def approve_statement(statement_id: int, reviewer: Reviewer, db: Session = Depends(get_db)):
    return _approve(db, _get_or_404(db, Statement, statement_id), reviewer, _statement)


class RejectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


def _reject(db: Session, row, body: RejectBody, reviewer: str, serialize):
    try:
        review.reject(db, row, body.reason, reviewer)
    except review.ReviewError as e:
        _raise(e)
    return serialize(row)


@router.post("/transactions/{transaction_id}/reject")
def reject_transaction(transaction_id: int, body: RejectBody, reviewer: Reviewer, db: Session = Depends(get_db)):
    return _reject(db, _get_or_404(db, Transaction, transaction_id), body, reviewer, _transaction)


@router.post("/statements/{statement_id}/reject")
def reject_statement(statement_id: int, body: RejectBody, reviewer: Reviewer, db: Session = Depends(get_db)):
    return _reject(db, _get_or_404(db, Statement, statement_id), body, reviewer, _statement)


class ApproveAllBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resolve_alerts: bool = False


@router.post("/documents/{document_id}/approve-all")
def approve_all(document_id: int, reviewer: Reviewer, body: ApproveAllBody | None = None,
                db: Session = Depends(get_db)):
    doc = _get_or_404(db, Document, document_id)
    return review.approve_all(db, doc, reviewer, resolve_alerts=bool(body and body.resolve_alerts))
