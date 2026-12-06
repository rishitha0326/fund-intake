"""Part 12 search tests (7-18) on real page text from the golden generators.

The four goldens give five chunks, one per page (every page is under 800
characters): capital_call_granite pages 1 and 2, capital_call_cedar page 1,
distribution_granite page 1, statement_granite page 1. The three Granite
documents match Granite Peak Capital Partners III / Alder Family Trust; Cedar's
fund and investor are not in the seed data, so Cedar has no fund or holding.
"""
from datetime import date

from sqlalchemy import func, select, text

from fakes_llm import FakeLLM
from fixtures import make_text_pdf
from models import Chunk, DocumentPage, Statement, Transaction
from retrieval.search import SearchFilters, sanitize_query, search_chunks
from search_helpers import search_env  # noqa: F401  (fixture)


def search(env, q, limit=8, **filters):
    with env.Session() as db:
        return search_chunks(q, SearchFilters(**filters), limit=limit, db=db)


def pages(hits):
    return {(h.document_id, h.page_number) for h in hits}


def test_7_unique_phrase_returns_its_document_and_page_first(search_env):
    hits = search(search_env, "Example National Bank")
    assert hits, "no hits"
    assert (hits[0].document_id, hits[0].page_number) == (search_env.docs["capital_call_granite"], 2)
    assert hits[0].filename == "capital_call_granite.pdf" and hits[0].doc_type == "capital_call"
    assert len(hits) == 1


def test_8_investor_name_returns_every_document_of_that_investor_only(search_env):
    granite = {search_env.docs[n] for n in ("capital_call_granite", "distribution_granite", "statement_granite")}
    hits = search(search_env, "Alder Family Trust", limit=25)
    assert {h.document_id for h in hits} == granite
    assert len(hits) == 4  # capital call pages 1 and 2, distribution, statement
    birch = search(search_env, "Birch Street Holdings")
    assert {h.document_id for h in birch} == {search_env.docs["capital_call_cedar"]}


def test_9_fund_name_in_the_header_finds_a_page_that_does_not_name_the_fund(search_env):
    # Page 2 of this notice never names the fund; the header (from the match) does.
    pdf = make_text_pdf([
        "Granite Peak Capital Partners III, L.P.\nCAPITAL CALL NOTICE No. 4\nTo: Alder Family Trust",
        "Wire Instructions\nBank: Quarry Savings\nPlease remit by the due date.",
    ])
    search_env.fake.fixture = "capital_call_granite"
    r = search_env.client.post("/documents", files={"file": ("extra.pdf", pdf, "application/pdf")})
    assert r.status_code == 202, r.text
    doc_id = r.json()["id"]
    with search_env.Session() as db:
        page2 = db.scalar(select(DocumentPage).where(DocumentPage.document_id == doc_id,
                                                     DocumentPage.page_number == 2))
        chunk = db.scalar(select(Chunk).where(Chunk.document_id == doc_id, Chunk.page_number == 2))
    assert "granite" not in page2.text.lower()
    assert chunk.header.startswith("Fund: Granite Peak Capital Partners III | Investor: Alder Family Trust")
    hits = search(search_env, "Granite Peak Quarry")  # "Quarry" only on that page, "Granite" only in its header
    assert pages(hits) == {(doc_id, 2)}
    assert (doc_id, 2) in pages(search(search_env, "Granite Peak", limit=25))


def test_10_fts_operators_are_harmless_and_match_the_plain_words(search_env):
    plain = search(search_env, "wire instructions bank")
    assert plain
    for noisy in ('"wire" AND (instructions) bank*', 'wire: instructions ^bank', 'wire-instructions OR NOT bank',
                  'NEAR(wire instructions) "bank"', 'wire + instructions - bank'):
        assert search(search_env, noisy) == plain, noisy
    assert sanitize_query('"wire" AND (instructions) bank*') == '"wire" "instructions" "bank"'


def test_11_empty_and_operator_only_queries_return_no_hits(search_env):
    for q in ("", "   ", "AND OR NOT", '"" () : * ^ -', "NEAR ( ) AND"):
        assert search(search_env, q) == [], q
        assert sanitize_query(q) == ""


def test_12_filters_narrow_results_to_a_hand_count(search_env):
    docs = search_env.docs
    # "investor" is on all five pages ("Investor ID", "Investor", "investor relations").
    assert len(search(search_env, "investor", limit=25)) == 5
    by_fund = search(search_env, "investor", limit=25, fund_id=search_env.granite_fund_id)
    assert pages(by_fund) == {(docs["capital_call_granite"], 1), (docs["capital_call_granite"], 2),
                              (docs["distribution_granite"], 1), (docs["statement_granite"], 1)}
    by_type = search(search_env, "investor", limit=25, doc_type="capital_call")
    assert pages(by_type) == {(docs["capital_call_granite"], 1), (docs["capital_call_granite"], 2),
                              (docs["capital_call_cedar"], 1)}
    november = search(search_env, "investor", limit=25, date_from=date(2026, 11, 1), date_to=date(2026, 11, 30))
    assert pages(november) == pages(by_type)  # notices of 2026-11-14 and 2026-11-20
    before = search(search_env, "investor", limit=25, date_to=date(2026, 10, 31))
    assert pages(before) == {(docs["distribution_granite"], 1), (docs["statement_granite"], 1)}  # 10-23, 09-30
    combined = search(search_env, "investor", limit=25, fund_id=search_env.granite_fund_id,
                      doc_type="capital_call", date_from=date(2026, 11, 15))
    assert combined == []  # Granite's call is dated 11-14; Cedar (11-20) has no fund
    holding_id = search_env.documents["statement_granite"].holding_id
    assert len(search(search_env, "investor", limit=25, holding_id=holding_id)) == 4
    with search_env.Session() as db:
        investor_id = db.execute(text("SELECT investor_id FROM holdings WHERE id = :h"), {"h": holding_id}).scalar()
    assert len(search(search_env, "investor", limit=25, investor_id=investor_id)) == 4


def test_13_posted_only_needs_a_posted_row(search_env):
    assert search(search_env, "investor", posted_only=True) == []
    doc_id = search_env.docs["distribution_granite"]
    with search_env.Session() as db:
        txn = db.scalar(select(Transaction).where(Transaction.document_id == doc_id).limit(1))
        txn.status, txn.posted_by = "posted", "test"
        db.commit()
    assert pages(search(search_env, "investor", posted_only=True)) == {(doc_id, 1)}
    statement_doc = search_env.docs["statement_granite"]
    with search_env.Session() as db:
        db.execute(text("UPDATE statements SET status = 'posted' WHERE document_id = :d"), {"d": statement_doc})
        db.commit()
    assert pages(search(search_env, "investor", posted_only=True)) == {(doc_id, 1), (statement_doc, 1)}


def test_14_ordering_is_deterministic(search_env):
    first = search(search_env, "capital", limit=25)
    assert len(first) == 5
    assert search(search_env, "capital", limit=25) == first
    keys = [(-h.score, h.document_id, h.page_number) for h in first]
    assert keys == sorted(keys)


def test_15_snippets_bracket_the_matched_terms(search_env):
    hit = search(search_env, "national bank")[0]
    assert "[National]" in hit.snippet and "[Bank]" in hit.snippet
    assert "<b>" not in hit.snippet


def test_16_limit_is_capped_at_25(search_env):
    doc_id = search_env.docs["capital_call_cedar"]
    with search_env.Session() as db:
        db.add_all(Chunk(document_id=doc_id, page_number=1, chunk_index=10 + i, text=f"zebra row {i}",
                         header="") for i in range(30))
        db.commit()
    assert len(search(search_env, "zebra", limit=100)) == 25
    assert len(search(search_env, "zebra")) == 8  # default
    assert len(search_env.client.get("/search", params={"q": "zebra", "limit": 100}).json()["hits"]) == 25


def test_17_reprocess_does_not_duplicate_chunks(search_env):
    doc_id = search_env.docs["capital_call_granite"]

    def count():
        with search_env.Session() as db:
            return db.scalar(select(func.count(Chunk.id)).where(Chunk.document_id == doc_id))

    before = count()
    assert before == 2
    for _ in range(2):
        assert search_env.client.post(f"/documents/{doc_id}/reprocess").status_code == 202
        assert count() == before
    assert search_env.client.post(f"/documents/{doc_id}/index").json() == {"document_id": doc_id, "chunks": 2}
    assert count() == before
    assert len(search(search_env, "Example National Bank")) == 1


def _results(env, queries):
    return {q: [(h.chunk_id, h.page_number, h.score) for h in search(env, q, limit=25)] for q in queries}


def test_18_fts_stays_in_sync_with_direct_row_changes(search_env):
    doc_id = search_env.docs["capital_call_cedar"]
    with search_env.Session() as db:
        db.execute(text("INSERT INTO chunks (document_id, page_number, chunk_index, text, header) "
                        "VALUES (:d, 1, 5, 'Pelican clause about the escrow account', 'Fund: Test')"), {"d": doc_id})
        db.execute(text("INSERT INTO chunks (document_id, page_number, chunk_index, text, header) "
                        "VALUES (:d, 1, 6, 'Heron clause about the escrow agent', '')"), {"d": doc_id})
        db.execute(text("UPDATE chunks SET text = 'Osprey clause about the escrow agent' WHERE chunk_index = 6"))
        db.execute(text("DELETE FROM chunks WHERE chunk_index = 5"))
        db.commit()
    queries = ["escrow", "pelican", "heron", "osprey", "investor", "Alder Family Trust", "test"]
    synced = _results(search_env, queries)
    assert synced["pelican"] == [] and synced["heron"] == [] and len(synced["osprey"]) == 1
    assert synced["test"] == []  # the deleted row's header is gone too
    with search_env.Session() as db:
        db.execute(text("INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')"))
        db.execute(text("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')"))
        db.execute(text("INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')"))
        db.commit()
    assert _results(search_env, queries) == synced
