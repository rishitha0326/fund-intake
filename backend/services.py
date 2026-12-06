"""Document intake: validate, de-duplicate by SHA-256, store, record."""
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import storage
from extraction_text import extract_pages
from models import Alert, Document, DocumentPage
from uploads import validate_pdf


class ExtractionError(Exception):
    """The PDF passed validation but its text could not be extracted."""


@dataclass(frozen=True)
class RegisterResult:
    status: Literal["created", "duplicate"]
    document_id: int
    alert_id: int | None = None
    sha256: str | None = None
    page_count: int | None = None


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
        status="uploaded",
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
    return RegisterResult("created", doc.id, sha256=sha, page_count=page_count)
