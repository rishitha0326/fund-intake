"""Review and posting (Part 9): edit, approve and reject draft rows.

Rules:
- Nothing posts without an explicit approval by a named reviewer.
- Posted (and rejected) rows are immutable through the API. Every write to a
  transaction or statement row goes through write_draft(), a conditional
  UPDATE ... WHERE status = 'draft'. Zero rows updated means the row is no
  longer a draft and the write is refused (409), so no path can change a
  posted row, and two approvals racing each other post once.
- Every changed field of a draft transaction gets a transaction_edits row.
- A row posts only with a holding and with no unresolved error alert on its
  document.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from models import TXN_TYPES, Alert, Document, Holding, Round, Statement, Transaction, TransactionEdit
from money import from_cents, to_cents

Row = Transaction | Statement
KIND = {Transaction: "transaction", Statement: "statement"}


class ReviewError(Exception):
    """Refused review action. status_code is the HTTP status to return."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class NotDraft(ReviewError):
    def __init__(self, row: Row):
        super().__init__(409, f"{KIND[type(row)].capitalize()} {row.id} is {row.status}; only draft rows can be changed.")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---- The one guard every write path uses ------------------------------------------

def require_draft(row: Row) -> None:
    """Early, readable refusal. write_draft repeats the check atomically."""
    if row.status != "draft":
        raise NotDraft(row)


def write_draft(db: Session, row: Row, **values) -> None:
    """UPDATE the row WHERE status = 'draft'. Raises NotDraft (409) if it is no
    longer a draft, for example because another request posted it first. No commit."""
    model = type(row)
    result = db.execute(
        update(model).where(model.id == row.id, model.status == "draft").values(**values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        db.refresh(row)
        raise NotDraft(row)
    db.refresh(row)


# ---- Checks shared by approve and approve-all ---------------------------------------

def error_alerts(db: Session, document_id: int) -> list[Alert]:
    return list(db.scalars(select(Alert).where(
        Alert.document_id == document_id, Alert.severity == "error", Alert.resolved_at.is_(None)
    ).order_by(Alert.id)))


def approval_blocker(db: Session, row: Row) -> str | None:
    """Why this draft cannot post (422), or None."""
    if row.holding_id is None:
        return "Assign a holding before approving"
    alerts = error_alerts(db, row.document_id)
    if alerts:
        types = ", ".join(sorted({a.type for a in alerts}))
        return f"Resolve the document's unresolved error alerts before approving ({types})"
    return None


def _post(db: Session, row: Row, reviewer: str) -> None:
    now = _now()
    write_draft(db, row, status="posted", posted_at=now, posted_by=reviewer, reviewed_by=reviewer)


# ---- Approve ------------------------------------------------------------------------

@dataclass
class ApproveResult:
    row: Row
    already_posted: bool = False  # a safe retry by the same reviewer


def approve(db: Session, row: Row, reviewer: str) -> ApproveResult:
    """POST /transactions|statements/{id}/approve."""
    if row.status == "posted" and row.posted_by == reviewer:
        return ApproveResult(row, already_posted=True)
    require_draft(row)
    blocker = approval_blocker(db, row)
    if blocker:
        raise ReviewError(422, blocker)
    try:
        _post(db, row, reviewer)
    except NotDraft:
        # Lost a race. The same reviewer's double click is a no-op; anyone else gets 409.
        if row.status == "posted" and row.posted_by == reviewer:
            return ApproveResult(row, already_posted=True)
        raise
    complete_if_reviewed(db, row.document_id)
    db.commit()
    return ApproveResult(row)


# ---- Reject -------------------------------------------------------------------------

def reject(db: Session, row: Row, reason: str, reviewer: str) -> Row:
    require_draft(row)
    write_draft(db, row, status="rejected", rejected_reason=reason, reviewed_by=reviewer)
    complete_if_reviewed(db, row.document_id)
    db.commit()
    return row


# ---- Edit ---------------------------------------------------------------------------

EDITABLE = ("amount", "effective_date", "type", "holding_id", "round_id")


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def edit_transaction(db: Session, txn: Transaction, changes: dict, reviewer: str) -> list[TransactionEdit]:
    """PATCH /transactions/{id}. changes holds only the fields the client sent.
    Validates the final values, updates the draft and records one
    transaction_edits row per changed field, all in one transaction."""
    require_draft(txn)
    unknown = set(changes) - set(EDITABLE)
    if unknown or not changes:
        raise ReviewError(422, f"Send at least one of: {', '.join(EDITABLE)}")

    values: dict = {}
    if "amount" in changes:
        raw = changes["amount"]
        try:
            cents = to_cents(raw) if isinstance(raw, str) else None
        except ValueError:
            cents = None
        if cents is None:
            raise ReviewError(422, "amount must be a string like \"1250.00\" with at most 2 decimal places")
        if cents <= 0:
            raise ReviewError(422, "amount must be greater than zero")
        values["amount_cents"] = cents
    if "effective_date" in changes:
        if changes["effective_date"] is None:
            raise ReviewError(422, "effective_date cannot be empty")
        values["effective_date"] = changes["effective_date"]
    if "type" in changes:
        if changes["type"] not in TXN_TYPES:
            raise ReviewError(422, f"type must be one of {', '.join(TXN_TYPES)}")
        values["type"] = changes["type"]
    if "holding_id" in changes:
        if changes["holding_id"] is None or db.get(Holding, changes["holding_id"]) is None:
            raise ReviewError(422, f"holding_id {changes['holding_id']} does not exist")
        values["holding_id"] = changes["holding_id"]
    if "round_id" in changes:
        if changes["round_id"] is not None and db.get(Round, changes["round_id"]) is None:
            raise ReviewError(422, f"round_id {changes['round_id']} does not exist")
        values["round_id"] = changes["round_id"]

    # The round must fit the final holding (same fund) and, on calls and
    # distributions, the final row type.
    holding_id = values.get("holding_id", txn.holding_id)
    round_id = values.get("round_id", txn.round_id)
    row_type = values.get("type", txn.type)
    if round_id is not None and {"holding_id", "round_id", "type"} & set(changes):
        rnd = db.get(Round, round_id)
        holding = db.get(Holding, holding_id) if holding_id is not None else None
        if holding is None:
            raise ReviewError(422, "Assign a holding before setting a round")
        if rnd.fund_id != holding.fund_id:
            raise ReviewError(422, f"round {round_id} belongs to a different fund than holding {holding_id}")
        if row_type in ("capital_call", "distribution") and rnd.round_type != row_type:
            raise ReviewError(422, f"round {round_id} is a {rnd.round_type} round, not {row_type}")

    edits = []
    for field, column in (("amount", "amount_cents"), ("effective_date", "effective_date"), ("type", "type"),
                          ("holding_id", "holding_id"), ("round_id", "round_id")):
        if column not in values:
            continue
        old, new = getattr(txn, column), values[column]
        if old == new:
            continue  # unchanged: nothing to record
        if column == "amount_cents":
            old, new = from_cents(old), from_cents(new)
        edits.append(TransactionEdit(transaction_id=txn.id, field=field, old_value=_text(old),
                                     new_value=_text(new), edited_by=reviewer))
    if not edits:
        return []
    write_draft(db, txn, **{k: v for k, v in values.items()})
    db.add_all(edits)
    db.commit()
    return edits


# ---- Document level -----------------------------------------------------------------

def draft_counts(db: Session, document_id: int) -> tuple[int, int]:
    t = db.scalar(select(func.count(Transaction.id)).where(
        Transaction.document_id == document_id, Transaction.status == "draft"))
    s = db.scalar(select(func.count(Statement.id)).where(
        Statement.document_id == document_id, Statement.status == "draft"))
    return t, s


def complete_if_reviewed(db: Session, document_id: int) -> None:
    """A document whose rows were all reviewed (none left in draft, at least one
    posted or rejected) is completed. No commit."""
    doc = db.get(Document, document_id)
    if doc is None or doc.status == "completed" or any(draft_counts(db, document_id)):
        return
    reviewed = db.scalar(select(func.count(Transaction.id)).where(
        Transaction.document_id == document_id, Transaction.status.in_(("posted", "rejected")))) + \
        db.scalar(select(func.count(Statement.id)).where(
            Statement.document_id == document_id, Statement.status.in_(("posted", "rejected"))))
    if reviewed:
        doc.status = "completed"
        if doc.pipeline_finished_at is None:
            doc.pipeline_finished_at = _now()


def approve_all(db: Session, doc: Document, reviewer: str, resolve_alerts: bool = False) -> dict:
    """POST /documents/{id}/approve-all. Posts every draft that passes the approve
    checks and reports each row; never stops at the first failure."""
    resolved: list[int] = []
    if resolve_alerts:
        now = _now()
        for alert in error_alerts(db, doc.id):
            alert.resolved_at = now
            alert.resolved_by = reviewer
            resolved.append(alert.id)
        db.commit()

    rows: list[Row] = list(db.scalars(select(Transaction).where(
        Transaction.document_id == doc.id, Transaction.status == "draft").order_by(Transaction.id)))
    rows += list(db.scalars(select(Statement).where(
        Statement.document_id == doc.id, Statement.status == "draft").order_by(Statement.id)))

    results = []
    for row in rows:
        result = {"id": row.id, "kind": KIND[type(row)]}
        blocker = approval_blocker(db, row)
        if blocker:
            results.append(result | {"status": "skipped", "reason": blocker})
            continue
        try:
            _post(db, row, reviewer)
            db.commit()
            results.append(result | {"status": "posted", "reason": None})
        except NotDraft as e:
            results.append(result | {"status": "skipped", "reason": e.detail})

    complete_if_reviewed(db, doc.id)
    db.commit()
    db.refresh(doc)
    return {"document_id": doc.id, "document_status": doc.status, "results": results,
            "resolved_alert_ids": resolved}
