"""Part 9 review and posting tests (1-18): reviewer header, draft edits with an
audit trail, approve, reject, bulk approve, and the posted-row guard.
Temp database per test; FakeLLM serves classification and extraction."""
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import config
import review
from conftest import without_reviewer, seed_reference_data
from database import get_db, init_db
from fakes_llm import FakeLLM
from fixtures import GOLDEN_FIXTURES
from main import app
from models import Alert, Document, Fund, Holding, Investor, Statement, Transaction, TransactionEdit

ALICE = {"X-Reviewer": "Alice"}
BOB = {"X-Reviewer": "Bob"}


@pytest.fixture
def env(tmp_path, storage_tmp, monkeypatch, fake_llm, fake_extraction):
    monkeypatch.setattr(config, "TODAY_OVERRIDE", date(2026, 12, 6))
    fake = FakeLLM()
    fake_llm.client = fake
    fake_extraction.client = fake
    engine = create_engine(f"sqlite:///{tmp_path / 'review.db'}", connect_args={"check_same_thread": False})
    init_db(bind=engine)
    seed_reference_data(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _db
    yield TestClient(app, headers={"X-Reviewer": "tester"}), Session
    app.dependency_overrides.clear()


def upload_golden(client, fixture: str) -> int:
    pdf, _ = GOLDEN_FIXTURES[fixture]()
    r = client.post("/documents", files={"file": (f"{fixture}.pdf", pdf, "application/pdf")})
    assert r.status_code == 202, r.text
    return r.json()["id"]


def txns(Session, doc_id) -> list[Transaction]:
    with Session() as db:
        return list(db.scalars(select(Transaction).where(Transaction.document_id == doc_id).order_by(Transaction.id)))


def txn(Session, txn_id) -> Transaction:
    with Session() as db:
        return db.get(Transaction, txn_id)


def doc_status(Session, doc_id) -> str:
    with Session() as db:
        return db.get(Document, doc_id).status


def edits(Session, txn_id) -> list[TransactionEdit]:
    with Session() as db:
        return list(db.scalars(select(TransactionEdit).where(TransactionEdit.transaction_id == txn_id)
                               .order_by(TransactionEdit.id)))


def add_error_alert(Session, doc_id) -> int:
    with Session() as db:
        alert = Alert(type="identity_conflict", severity="error", document_id=doc_id, message="test blocker")
        db.add(alert)
        db.commit()
        return alert.id


def granite_call(env) -> tuple[int, Transaction, Transaction]:
    """Upload the Granite capital call: a capital_call row and a fee row, both
    matched to Alder Family Trust / Granite Peak III, with a round."""
    client, Session = env
    doc_id = upload_golden(client, "capital_call_granite")
    rows = {t.type: t for t in txns(Session, doc_id)}
    assert set(rows) == {"capital_call", "fee"}
    assert all(t.status == "draft" and t.holding_id is not None for t in rows.values())
    assert review.error_alerts(Session(), doc_id) == []
    return doc_id, rows["capital_call"], rows["fee"]


def other_fund_holding(Session, round_fund_id: int) -> int:
    with Session() as db:
        return db.scalar(select(Holding.id).where(Holding.fund_id != round_fund_id).order_by(Holding.id))


# ---- 1: reviewer header ----------------------------------------------------------

def test_1_every_write_endpoint_needs_x_reviewer(env):
    client, Session = env
    doc_id, call, _ = granite_call(env)
    st_doc = upload_golden(client, "statement_granite")
    with Session() as db:
        st_id = db.scalar(select(Statement.id).where(Statement.document_id == st_doc))
    writes = [
        ("patch", f"/transactions/{call.id}", {"amount": "1.00"}),
        ("post", f"/transactions/{call.id}/approve", None),
        ("post", f"/transactions/{call.id}/reject", {"reason": "x"}),
        ("post", f"/statements/{st_id}/approve", None),
        ("post", f"/statements/{st_id}/reject", {"reason": "x"}),
        ("post", f"/documents/{doc_id}/approve-all", None),
    ]
    with without_reviewer(client):
        for headers in ({}, {"X-Reviewer": ""}, {"X-Reviewer": "   "}):
            for method, url, body in writes:
                r = client.request(method.upper(), url, json=body, headers=headers)
                assert r.status_code == 400, (method, url, headers, r.text)
                assert r.json() == {"detail": "X-Reviewer header is required"}
    r = client.post(f"/transactions/{call.id}/approve", headers={"X-Reviewer": "x" * 81})
    assert r.status_code == 400
    # Nothing changed.
    assert {t.status for t in txns(Session, doc_id)} == {"draft"}
    assert edits(Session, call.id) == []


# ---- 2-5: editing ----------------------------------------------------------------

def test_2_patch_amount_records_an_edit(env):
    client, Session = env
    doc_id, call, _ = granite_call(env)
    old = call.amount_cents
    r = client.patch(f"/transactions/{call.id}", json={"amount": "12345.67"}, headers=ALICE)
    assert r.status_code == 200, r.text
    assert r.json()["amount"] == "12345.67" and r.json()["status"] == "draft"
    assert txn(Session, call.id).amount_cents == 1_234_567
    [e] = edits(Session, call.id)
    assert (e.field, e.old_value, e.new_value, e.edited_by) == ("amount", f"{old / 100:.2f}", "12345.67", "Alice")
    assert e.edited_at is not None


def test_3_patch_posted_row_is_409(env):
    client, Session = env
    _, call, _ = granite_call(env)
    assert client.post(f"/transactions/{call.id}/approve", headers=ALICE).status_code == 200
    r = client.patch(f"/transactions/{call.id}", json={"amount": "1.00"}, headers=ALICE)
    assert r.status_code == 409
    assert txn(Session, call.id).amount_cents == call.amount_cents
    assert edits(Session, call.id) == []


@pytest.mark.parametrize("amount", ["0.00", "12.345", "-5.00", "abc"])
def test_4_patch_bad_amount_is_422(env, amount):
    client, Session = env
    _, call, fee = granite_call(env)
    for row in (call, fee):  # fee rows must be positive too
        r = client.patch(f"/transactions/{row.id}", json={"amount": amount}, headers=ALICE)
        assert r.status_code == 422, r.text
        assert txn(Session, row.id).amount_cents == row.amount_cents
        assert edits(Session, row.id) == []


def test_5_patch_holding_in_other_fund_than_round_is_422(env):
    client, Session = env
    _, call, _ = granite_call(env)
    assert call.round_id is not None
    with Session() as db:
        round_fund = db.get(Holding, call.holding_id).fund_id
    other = other_fund_holding(Session, round_fund)
    r = client.patch(f"/transactions/{call.id}", json={"holding_id": other}, headers=ALICE)
    assert r.status_code == 422 and "different fund" in r.json()["detail"]
    assert txn(Session, call.id).holding_id == call.holding_id
    # A holding that does not exist and an unknown type are refused too.
    assert client.patch(f"/transactions/{call.id}", json={"holding_id": 9999}, headers=ALICE).status_code == 422
    assert client.patch(f"/transactions/{call.id}", json={"type": "dividend"}, headers=ALICE).status_code == 422
    # Moving the holding and clearing the round together is allowed.
    r = client.patch(f"/transactions/{call.id}", json={"holding_id": other, "round_id": None}, headers=ALICE)
    assert r.status_code == 200, r.text
    assert sorted(e.field for e in edits(Session, call.id)) == ["holding_id", "round_id"]


# ---- 6-10: approve ---------------------------------------------------------------

def test_6_approve_posts_the_row(env):
    client, Session = env
    _, call, _ = granite_call(env)
    r = client.post(f"/transactions/{call.id}/approve", headers=ALICE)
    assert r.status_code == 200, r.text
    row = txn(Session, call.id)
    assert (row.status, row.posted_by, row.reviewed_by) == ("posted", "Alice", "Alice")
    assert row.posted_at is not None
    assert r.json()["already_posted"] is False


def test_7_second_approve_by_same_reviewer_is_200_and_keeps_posted_at(env):
    client, Session = env
    _, call, _ = granite_call(env)
    assert client.post(f"/transactions/{call.id}/approve", headers=ALICE).status_code == 200
    first = txn(Session, call.id).posted_at
    r = client.post(f"/transactions/{call.id}/approve", headers=ALICE)
    assert r.status_code == 200 and r.json()["already_posted"] is True
    assert txn(Session, call.id).posted_at == first
    # A different reviewer cannot re-approve it.
    assert client.post(f"/transactions/{call.id}/approve", headers=BOB).status_code == 409
    assert txn(Session, call.id).posted_by == "Alice"


def test_8_approve_without_holding_is_422(env):
    client, Session = env
    _, call, _ = granite_call(env)
    with Session() as db:
        db.get(Transaction, call.id).holding_id = None
        db.commit()
    r = client.post(f"/transactions/{call.id}/approve", headers=ALICE)
    assert r.status_code == 422
    assert r.json() == {"detail": "Assign a holding before approving"}
    assert txn(Session, call.id).status == "draft"


def test_9_approve_with_unresolved_error_alert_is_422(env):
    client, Session = env
    doc_id, call, _ = granite_call(env)
    alert_id = add_error_alert(Session, doc_id)
    r = client.post(f"/transactions/{call.id}/approve", headers=ALICE)
    assert r.status_code == 422 and "error alert" in r.json()["detail"]
    assert txn(Session, call.id).status == "draft"
    # Resolving the alert unblocks it.
    assert client.post(f"/alerts/{alert_id}/resolve", headers=ALICE).status_code == 200
    assert client.post(f"/transactions/{call.id}/approve", headers=ALICE).status_code == 200


def test_10_racing_approvals_post_once(env):
    _, Session = env
    _, call, _ = granite_call(env)
    first, second = Session(), Session()
    try:
        stale = second.get(Transaction, call.id)  # loaded while still a draft
        assert stale.status == "draft"
        # The first click posts the row; the status changes under the second.
        review.approve(first, first.get(Transaction, call.id), "Alice")
        with pytest.raises(review.ReviewError) as e:
            review.approve(second, stale, "Bob")
        assert e.value.status_code == 409
        # The conditional UPDATE itself refuses a row that is no longer a draft.
        with pytest.raises(review.NotDraft):
            review.write_draft(second, second.get(Transaction, call.id), status="posted", posted_by="Bob")
    finally:
        first.close()
        second.close()
    row = txn(Session, call.id)
    assert (row.status, row.posted_by) == ("posted", "Alice")


# ---- 11: reject ------------------------------------------------------------------

def test_11_reject_needs_a_reason_and_never_posts(env):
    client, Session = env
    doc_id, _, fee = granite_call(env)
    for body in ({"reason": ""}, {"reason": "   "}, {}, {"reason": "x" * 301}):
        r = client.post(f"/transactions/{fee.id}/reject", json=body, headers=ALICE)
        assert r.status_code == 422, body
    assert txn(Session, fee.id).status == "draft"

    r = client.post(f"/transactions/{fee.id}/reject", json={"reason": "fee belongs to another notice"}, headers=ALICE)
    assert r.status_code == 200, r.text
    row = txn(Session, fee.id)
    assert (row.status, row.rejected_reason, row.reviewed_by) == ("rejected", "fee belongs to another notice", "Alice")
    assert row.posted_at is None and row.posted_by is None
    posted = client.get("/transactions", params={"status": "posted"}).json()
    assert fee.id not in [t["id"] for t in posted]
    # A rejected row cannot be approved or edited.
    assert client.post(f"/transactions/{fee.id}/approve", headers=ALICE).status_code == 409
    assert client.patch(f"/transactions/{fee.id}", json={"amount": "1.00"}, headers=ALICE).status_code == 409


# ---- 12-14: approve-all ----------------------------------------------------------

def test_12_approve_all_posts_valid_rows_and_skips_the_rest(env):
    client, Session = env
    doc_id, call, fee = granite_call(env)
    with Session() as db:
        db.get(Transaction, fee.id).holding_id = None
        db.commit()
    r = client.post(f"/documents/{doc_id}/approve-all", headers=ALICE)
    assert r.status_code == 200, r.text
    results = {x["id"]: x for x in r.json()["results"]}
    assert len(results) == 2
    assert results[call.id] == {"id": call.id, "kind": "transaction", "status": "posted", "reason": None}
    assert results[fee.id]["status"] == "skipped"
    assert results[fee.id]["reason"] == "Assign a holding before approving"
    assert doc_status(Session, doc_id) == "needs_review"
    assert txn(Session, fee.id).status == "draft"


def test_13_approve_all_with_every_row_valid_completes_the_document(env):
    client, Session = env
    doc_id, _, _ = granite_call(env)
    r = client.post(f"/documents/{doc_id}/approve-all", headers=ALICE)
    assert [x["status"] for x in r.json()["results"]] == ["posted", "posted"]
    assert r.json()["document_status"] == "completed"
    assert doc_status(Session, doc_id) == "completed"
    with Session() as db:
        assert db.get(Document, doc_id).pipeline_finished_at is not None
    assert {(t.status, t.posted_by) for t in txns(Session, doc_id)} == {("posted", "Alice")}


def test_14_approve_all_resolve_alerts(env):
    client, Session = env
    doc_id, _, _ = granite_call(env)
    alert_id = add_error_alert(Session, doc_id)
    # Without the flag the alert blocks every row and stays open.
    r = client.post(f"/documents/{doc_id}/approve-all", headers=ALICE)
    assert {x["status"] for x in r.json()["results"]} == {"skipped"}
    with Session() as db:
        assert db.get(Alert, alert_id).resolved_at is None
    r = client.post(f"/documents/{doc_id}/approve-all", json={"resolve_alerts": True}, headers=ALICE)
    assert r.status_code == 200
    assert {x["status"] for x in r.json()["results"]} == {"posted"}
    assert r.json()["resolved_alert_ids"] == [alert_id]
    with Session() as db:
        assert db.get(Alert, alert_id).resolved_at is not None
    assert doc_status(Session, doc_id) == "completed"


# ---- 15-16: posted rows stay put -------------------------------------------------

def test_15_statement_approved_once_then_frozen(env):
    client, Session = env
    doc_id = upload_golden(client, "statement_granite")
    with Session() as db:
        st = db.scalar(select(Statement).where(Statement.document_id == doc_id))
    assert st.status == "draft" and st.holding_id is not None
    r = client.post(f"/statements/{st.id}/approve", headers=ALICE)
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["posted_by"]) == ("posted", "Alice")
    assert client.post(f"/statements/{st.id}/approve", headers=ALICE).json()["already_posted"] is True
    assert client.post(f"/statements/{st.id}/approve", headers=BOB).status_code == 409
    assert client.post(f"/statements/{st.id}/reject", json={"reason": "wrong"}, headers=ALICE).status_code == 409
    # Every path that rewrites a document's rows is refused.
    assert client.post(f"/documents/{doc_id}/match/override", json={"investor_id": 2}).status_code == 409
    assert client.post(f"/documents/{doc_id}/reprocess").status_code == 409
    with Session() as db, pytest.raises(review.NotDraft):
        review.write_draft(db, db.get(Statement, st.id), ending_capital_cents=1)
    with Session() as db:
        row = db.get(Statement, st.id)
        assert (row.status, row.ending_capital_cents, row.posted_by) == ("posted", 45_000_000, "Alice")
    assert doc_status(Session, doc_id) == "completed"


def test_16_reprocess_refused_with_posted_row(env):
    client, Session = env
    doc_id, call, fee = granite_call(env)
    assert client.post(f"/transactions/{call.id}/approve", headers=ALICE).status_code == 200
    before = [(t.id, t.status, t.amount_cents, t.posted_at) for t in txns(Session, doc_id)]
    r = client.post(f"/documents/{doc_id}/reprocess")
    assert r.status_code == 409 and "posted transactions" in r.json()["detail"]
    assert [(t.id, t.status, t.amount_cents, t.posted_at) for t in txns(Session, doc_id)] == before
    # Running the pipeline directly also leaves every row alone.
    import pipeline
    pipeline.run_pipeline(doc_id, Session)
    assert [(t.id, t.status, t.amount_cents, t.posted_at) for t in txns(Session, doc_id)] == before
    with Session() as db:
        assert "posted transactions" in db.get(Document, doc_id).pipeline_stop_reason


def test_reprocess_refused_after_an_edit_keeps_the_audit_trail(env):
    client, Session = env
    doc_id, call, _ = granite_call(env)
    assert client.patch(f"/transactions/{call.id}", json={"amount": "1.00"}, headers=ALICE).status_code == 200
    r = client.post(f"/documents/{doc_id}/reprocess")
    assert r.status_code == 409 and "edited" in r.json()["detail"]
    assert len(edits(Session, call.id)) == 1


# ---- 17-18: audit trail and queue ------------------------------------------------

def test_17_every_write_leaves_an_audit_trail(env):
    client, Session = env
    doc_id, call, fee = granite_call(env)
    client.patch(f"/transactions/{call.id}", json={"amount": "99.00", "effective_date": "2026-11-01"}, headers=BOB)
    client.patch(f"/transactions/{call.id}", json={"amount": "99.00"}, headers=BOB)  # no change: no edit row
    trail = [(e.field, e.new_value, e.edited_by) for e in edits(Session, call.id)]
    assert trail == [("amount", "99.00", "Bob"), ("effective_date", "2026-11-01", "Bob")]
    assert client.get(f"/transactions/{call.id}/edits").json()[0]["edited_by"] == "Bob"

    client.post(f"/transactions/{call.id}/approve", headers=ALICE)
    client.post(f"/transactions/{fee.id}/reject", json={"reason": "duplicate fee"}, headers=BOB)
    approved, rejected = txn(Session, call.id), txn(Session, fee.id)
    assert (approved.reviewed_by, approved.posted_by) == ("Alice", "Alice")
    assert (rejected.reviewed_by, rejected.rejected_reason) == ("Bob", "duplicate fee")
    # Every row reviewed: the document is completed and leaves the queue.
    assert doc_status(Session, doc_id) == "completed"


def test_18_queue_lists_documents_with_drafts_only(env):
    client, Session = env
    waiting, _, _ = granite_call(env)
    done = upload_golden(client, "distribution_granite")
    assert client.post(f"/documents/{done}/approve-all", headers=ALICE).json()["document_status"] == "completed"

    queue = {d["id"]: d for d in client.get("/review/queue").json()}
    assert waiting in queue and done not in queue
    entry = queue[waiting]
    assert entry["filename"] == "capital_call_granite.pdf" and entry["doc_type"] == "capital_call"
    assert entry["status"] == "needs_review"
    assert (entry["draft_transaction_count"], entry["draft_statement_count"]) == (2, 0)
    assert entry["can_approve_all"] is True
    assert isinstance(entry["unresolved_alert_count"], int)

    add_error_alert(Session, waiting)
    assert {d["id"]: d for d in client.get("/review/queue").json()}[waiting]["can_approve_all"] is False


def test_queue_entry_carries_next_action_context(env):
    """Read-only fields the Review page uses for its next-action line and grouping."""
    client, Session = env
    waiting, _, _ = granite_call(env)
    entry = {d["id"]: d for d in client.get("/review/queue").json()}[waiting]
    assert entry["open_alert_types"] == []
    assert entry["unassigned_draft_count"] == 0
    assert entry["pipeline_step"] == "finish"
    assert entry["pipeline_error"] is None and entry["pipeline_stop_reason"] is None
    assert entry["pipeline_finished_at"] is not None

    add_error_alert(Session, waiting)
    add_error_alert(Session, waiting)
    entry = {d["id"]: d for d in client.get("/review/queue").json()}[waiting]
    assert entry["open_alert_types"] == ["identity_conflict"]  # distinct, sorted
    detail = client.get(f"/documents/{waiting}/review").json()
    assert detail["open_alert_types"] == ["identity_conflict"]
    assert detail["pipeline_step"] == "finish" and "pipeline_error" in detail


# ---- Read endpoints --------------------------------------------------------------

def test_document_review_and_transaction_filters(env):
    client, Session = env
    doc_id, call, fee = granite_call(env)
    body = client.get(f"/documents/{doc_id}/review").json()
    assert [t["id"] for t in body["transactions"]] == [call.id, fee.id]
    assert all(t["source_page"] and t["source_quote"] for t in body["transactions"])
    assert body["pages"] and set(body["pages"][0]) == {"page_number", "has_text"}
    assert isinstance(body["alerts"], list) and body["statements"] == []

    assert [t["id"] for t in client.get("/transactions", params={"type": "fee", "document_id": doc_id}).json()] \
        == [fee.id]
    assert len(client.get("/transactions", params={"holding_id": call.holding_id}).json()) == 2
    assert client.get("/transactions", params={"type": "dividend"}).status_code == 422
