"""Part 12 search performance (test 22): 500 pages of generated text, one query
under 200 ms. Skip on slow machines with SKIP_PERF_TESTS=1."""
import os
import random
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import init_db
from models import Document, DocumentPage
from retrieval.indexing import index_document
from retrieval.search import SearchFilters, search_chunks

BUDGET_MS = 200
WORDS = ("capital call distribution notice partner fund commitment management fee return investor "
         "account wire bank escrow quarter portfolio realized gain statement balance unfunded drawdown "
         "agreement section payment remit reference general limited proceeds valuation").split()

pytestmark = pytest.mark.skipif(os.environ.get("SKIP_PERF_TESTS") == "1",
                                reason="SKIP_PERF_TESTS=1: search timing skipped on this machine")


def _page(rng: random.Random) -> str:
    paragraphs = []
    for _ in range(rng.randint(3, 6)):
        lines = [" ".join(rng.choice(WORDS) for _ in range(rng.randint(6, 14))) for _ in range(rng.randint(2, 6))]
        paragraphs.append("\n".join(lines))
    return "\n\n".join(paragraphs)


def test_22_search_over_500_pages_is_fast(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'perf.db'}")
    init_db(bind=engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    rng = random.Random(12)
    with Session() as db:
        for d in range(50):  # 50 documents x 10 pages
            doc = Document(sha256=f"{d:064x}", filename=f"perf-{d}.pdf", status="needs_review",
                           doc_type="capital_call", page_count=10)
            db.add(doc)
            db.flush()
            for n in range(1, 11):
                text = _page(rng) + (f"\nPelican escrow clause {d}" if n == 7 else "")
                db.add(DocumentPage(document_id=doc.id, page_number=n, text=text, char_count=len(text),
                                    has_text=True))
        db.commit()
        doc_ids = [i for (i,) in db.query(Document.id).all()]
        chunks = sum(index_document(i, db) for i in doc_ids)

        search_chunks("capital call notice", SearchFilters(), db=db)  # warm the page cache
        timings = []
        for _ in range(5):
            start = time.perf_counter()
            hits = search_chunks("pelican escrow clause", SearchFilters(doc_type="capital_call"), limit=25, db=db)
            timings.append((time.perf_counter() - start) * 1000)
    median = sorted(timings)[len(timings) // 2]
    print(f"\n[test_22] {chunks} chunks from 500 pages; query median {median:.2f} ms "
          f"(min {min(timings):.2f}, max {max(timings):.2f})")
    assert len(hits) == 25 and all(h.page_number == 7 for h in hits)
    assert median < BUDGET_MS, (
        f"search took {median:.1f} ms (budget {BUDGET_MS} ms). If this machine is simply slow, "
        f"rerun with SKIP_PERF_TESTS=1 to skip this timing test.")
