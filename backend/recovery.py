"""Stuck and interrupted documents (Part 15).

A document is stuck when its status is uploaded or processing, its pipeline has
not finished (pipeline_finished_at is null) and it was created more than
STUCK_AFTER ago. The pipeline runs in FastAPI BackgroundTasks inside the server
process, so a restart (or a crash) mid-run leaves such a document behind.

find_stuck() only reads (scripts/find_stuck.py). mark_interrupted() runs once at
startup (main.lifespan): each stuck document gets status needs_review, a
pipeline_error and one open pipeline_interrupted alert, so a reviewer sees it
and can reprocess it.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Alert, Document

STUCK_AFTER = timedelta(minutes=10)
STUCK_STATUSES = ("uploaded", "processing")
INTERRUPTED_MESSAGE = "Interrupted before finishing. Reprocess to retry."
INTERRUPTED_ALERT = "pipeline_interrupted"


def _utc_naive(dt: datetime) -> datetime:
    """SQLite returns naive UTC datetimes for created_at (CURRENT_TIMESTAMP)."""
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def find_stuck(db: Session, now: datetime | None = None, older_than: timedelta = STUCK_AFTER) -> list[Document]:
    cutoff = _utc_naive(now or datetime.now(timezone.utc)) - older_than
    return list(db.scalars(
        select(Document)
        .where(Document.status.in_(STUCK_STATUSES), Document.pipeline_finished_at.is_(None),
               Document.created_at < cutoff)
        .order_by(Document.id)
    ))


def mark_interrupted(db: Session, now: datetime | None = None) -> list[int]:
    """Mark every stuck document needs_review with an alert. One transaction. Returns the ids."""
    now = now or datetime.now(timezone.utc)
    docs = find_stuck(db, now)
    for doc in docs:
        doc.status = "needs_review"
        doc.pipeline_error = INTERRUPTED_MESSAGE
        doc.pipeline_finished_at = now
        open_alert = db.scalar(select(Alert.id).where(
            Alert.document_id == doc.id, Alert.type == INTERRUPTED_ALERT, Alert.resolved_at.is_(None)).limit(1))
        if open_alert is None:
            db.add(Alert(type=INTERRUPTED_ALERT, severity="error", document_id=doc.id,
                         message=f"{doc.filename}: processing was interrupted at step "
                                 f"{doc.pipeline_step or 'queued'} before it finished. "
                                 f"Reprocess to retry (POST /documents/{doc.id}/reprocess)."))
    db.commit()
    return [d.id for d in docs]
