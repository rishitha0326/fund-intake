"""Rebuild the search chunks of every document (Part 12), e.g. after the
migration on a database that already has documents. No model calls.

    cd backend && python scripts/reindex_all.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from database import SessionLocal, init_db  # noqa: E402
from models import Document  # noqa: E402
from retrieval.indexing import index_document  # noqa: E402


def main() -> None:
    init_db()
    with SessionLocal() as db:
        ids = db.scalars(select(Document.id).where(Document.status != "rejected").order_by(Document.id)).all()
        total = 0
        for doc_id in ids:
            total += index_document(doc_id, db)
        print(f"indexed {len(ids)} documents, {total} chunks")


if __name__ == "__main__":
    main()
