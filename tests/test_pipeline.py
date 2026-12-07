"""Part 8 pipeline tests (1-14): background upload, draft transactions and
statements, stop conditions, errors, idempotent reprocess. FakeLLM serves both
classification and extraction; nothing touches the network."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import config
import pipeline
from conftest import seed_reference_data
from database import get_db, init_db
from fakes_llm import FakeLLM, golden_expected
from fixtures import GOLDEN_FIXTURES, make_unsupported_letter_fixture
from main import app
from models import Alert, Document, Statement, Transaction
from money import to_cents


@pytest.fixture
def env(tmp_path, storage_tmp, monkeypatch):
    monkeypatch.setattr(config, "TODAY_OVERRIDE", date(2026, 12, 6))
    engine = create_engine(f"sqlite:///{tmp_path / 'pipeline.db'}", connect_args={"check_same_thread": False})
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
    # Whatever happened in the test, no document is left mid-pipeline.
    with Session() as db:
        stuck = db.scalars(select(Document.id).where(Document.status.in_(("processing", "uploaded")))).all()
    assert stuck == [], f"documents left in processing/uploaded: {stuck}"


@pytest.fixture
def use_fake(fake_llm, fake_extraction):
    """Install a FakeLLM as both the classifier client and the extraction client."""
    def _use(fake: FakeLLM) -> FakeLLM:
        fake_llm.client = fake
        fake_extraction.client = fake
        return fake
    return _use


def upload(client, pdf: bytes, name="notice.pdf"):
    return client.post("/documents", files={"file": (name, pdf, "application/pdf")})


def upload_golden(client, fixture: str) -> int:
    pdf, _ = GOLDEN_FIXTURES[fixture]()
    r = upload(client, pdf, name=f"{fixture}.pdf")
    assert r.status_code == 202, r.text
    return r.json()["id"]


def doc_of(Session, doc_id) -> Document:
    with Session() as db:
        return db.get(Document, doc_id)


def txns(Session, doc_id) -> list[Transaction]:
    with Session() as db:
        return list(db.scalars(select(Transaction).where(Transaction.document_id == doc_id).order_by(Transaction.id)))


def statements(Session, doc_id) -> list[Statement]:
    with Session() as db:
        return list(db.scalars(select(Statement).where(Statement.document_id == doc_id)))


def alerts(Session, doc_id, open_only=True) -> list[Alert]:
    with Session() as db:
        q = select(Alert).where(Alert.document_id == doc_id)
        if open_only:
            q = q.where(Alert.resolved_at.is_(None))
        return list(db.scalars(q.order_by(Alert.id)))


def by_type(rows) -> dict[str, list]:
    out: dict[str, list] = {}
    for row in rows:
        out.setdefault(row.type, []).append(row)
    return out


def cents(value: str) -> int:
    return to_cents(value)


# ---- 1, 12: capital calls ---------------------------------------------------------

def test_1_capital_call_with_fee(env, use_fake):
    client, Session = env
    use_fake(FakeLLM())
    doc_id = upload_golden(client, "capital_call_granite")
    expected = golden_expected("capital_call_granite")

    rows = by_type(txns(Session, doc_id))
    assert sorted(rows) == ["capital_call", "fee"]
    [call], [fee] = rows["capital_call"], rows["fee"]
    # The Granite total (106,250) includes the 6,250 fee, so the capital_call row
    # is the total less the fee rows; the fee is its own row (see test 12).
    assert call.amount_cents == cents(expected["fields"]["total_called_amount"]) - fee.amount_cents
    assert call.amount_cents == cents("100000.00")
    assert call.source_field == "total_called_amount (less fees)"
    assert fee.amount_cents == cents("6250.00") and fee.source_field == "line_items[1]"
    assert {t.status for t in (call, fee)} == {"draft"}
    assert call.effective_date == fee.effective_date == date(2026, 11, 14)
    # No row comes from the capital_call line item (line_items[0]).
    assert all(t.source_field != "line_items[0]" for t in txns(Session, doc_id))
    doc = doc_of(Session, doc_id)
    assert {t.holding_id for t in (call, fee)} == {doc.holding_id} and doc.holding_id is not None
    assert {t.round_id for t in (call, fee)} == {doc.round_id} and doc.round_id is not None


@pytest.mark.parametrize("total, fee_inclusive", [("106250.00", True), ("100000.00", False)])
def test_12_capital_call_fee_is_not_double_counted(env, use_fake, total, fee_inclusive):
    """Notices state either the called amount or the total due (called + fees).
    Either way the rows add up to called + fees, never called + 2 x fees."""
    client, Session = env
    use_fake(FakeLLM(value_override={"total_called_amount": total}))
    doc_id = upload_golden(client, "capital_call_granite")

    rows = by_type(txns(Session, doc_id))
    [call] = rows["capital_call"]
    fees = sum(t.amount_cents for t in rows["fee"])
    called = cents("100000.00")  # the capital_call line item
    assert fees == cents("6250.00")
    assert call.amount_cents == called  # the fee is not inside the capital_call row
    assert sum(t.amount_cents for t in txns(Session, doc_id)) == called + fees
    if fee_inclusive:
        assert called + fees == cents(total)
    else:
        assert call.amount_cents == cents(total) and call.source_field == "total_called_amount"


# ---- 2-3: distribution and statement ---------------------------------------------

def test_2_distribution_with_fee_and_return_of_capital(env, use_fake):
    client, Session = env
    use_fake(FakeLLM())
    doc_id = upload_golden(client, "distribution_granite")
    fields = golden_expected("distribution_granite")["fields"]

    rows = by_type(txns(Session, doc_id))
    assert {k: len(v) for k, v in rows.items()} == {"distribution": 1, "fee": 1, "return_of_capital": 1}
    assert sum(t.amount_cents for t in rows["distribution"]) == cents(fields["gross_distribution_amount"])
    assert rows["fee"][0].amount_cents == cents("1250.00")
    [roc] = rows["return_of_capital"]
    assert roc.amount_cents == cents(fields["return_of_capital_amount"])
    assert roc.source_field == "return_of_capital_amount (included in gross)"
    assert {t.effective_date for t in txns(Session, doc_id)} == {date(2026, 10, 30)}
    assert statements(Session, doc_id) == []


def test_3_statement_creates_one_draft_statement(env, use_fake):
    client, Session = env
    use_fake(FakeLLM())
    doc_id = upload_golden(client, "statement_granite")

    assert txns(Session, doc_id) == []
    [st] = statements(Session, doc_id)
    assert (st.status, st.as_of_date) == ("draft", date(2026, 9, 30))
    assert st.ending_capital_cents == 45_000_000
    assert st.contributions_to_date_cents == 40_000_000
    assert st.distributions_to_date_cents == 13_500_000
    assert st.holding_id == doc_of(Session, doc_id).holding_id is not None
    body = env[0].get(f"/documents/{doc_id}/statements").json()
    assert [s["ending_capital_cents"] for s in body] == [45_000_000]


# ---- 4-7: stops and failures ------------------------------------------------------

def test_4_unsupported_document_is_rejected(env, use_fake):
    client, Session = env
    use_fake(FakeLLM())
    r = upload(client, make_unsupported_letter_fixture(), name="letter.pdf")
    doc = doc_of(Session, r.json()["id"])
    assert doc.status == "rejected" and doc.pipeline_error is None
    assert doc.pipeline_step == "classify" and "rejected" in doc.pipeline_stop_reason
    assert doc.pipeline_finished_at is not None
    assert txns(Session, doc.id) == [] and statements(Session, doc.id) == []
    assert [a.type for a in alerts(Session, doc.id)] == ["unsupported_document"]


def test_5_unknown_fund_still_drafts_with_no_holding(env, use_fake):
    client, Session = env
    use_fake(FakeLLM())
    doc_id = upload_golden(client, "capital_call_cedar")

    doc = doc_of(Session, doc_id)
    assert doc.status == "needs_review" and doc.holding_id is None
    rows = txns(Session, doc_id)
    assert sorted(t.type for t in rows) == ["capital_call", "fee"]
    assert {t.holding_id for t in rows} == {None} and {t.round_id for t in rows} == {None}
    assert "fund_unmatched" in [a.type for a in alerts(Session, doc_id)]


def test_6_classifier_exception(env, use_fake):
    client, Session = env
    fake = use_fake(FakeLLM(classify_error=ConnectionError("network down")))
    doc_id = upload_golden(client, "capital_call_granite")

    doc = doc_of(Session, doc_id)
    assert doc.status == "needs_review" and doc.pipeline_error is None
    assert doc.pipeline_stop_reason == "classification needs review (classification_failed)"
    assert [a.type for a in alerts(Session, doc_id)] == ["classification_failed"]
    assert txns(Session, doc_id) == []
    assert fake.calls_for("record_extraction") == []


def test_7_exception_in_create_drafts_leaves_no_partial_rows(env, use_fake, monkeypatch):
    client, Session = env
    use_fake(FakeLLM())
    real_build = pipeline.build_drafts

    def build_then_break(*args, **kwargs):
        drafts = real_build(*args, **kwargs)
        bad = dict(drafts.transactions[0], amount_cents=None)  # NOT NULL fails on flush
        drafts.transactions.append(bad)  # after valid rows, so a partial write would show
        return drafts

    monkeypatch.setattr(pipeline, "build_drafts", build_then_break)
    doc_id = upload_golden(client, "capital_call_granite")

    doc = doc_of(Session, doc_id)
    assert doc.status == "needs_review"
    assert doc.pipeline_step == "create_drafts" and doc.pipeline_error.startswith("IntegrityError")
    assert "Traceback" not in doc.pipeline_error
    assert [a.type for a in alerts(Session, doc_id) if a.type == "pipeline_error"] == ["pipeline_error"]
    assert txns(Session, doc_id) == []

    # A reprocess with the bug gone clears the error and resolves the alert.
    monkeypatch.setattr(pipeline, "build_drafts", real_build)
    assert client.post(f"/documents/{doc_id}/reprocess").status_code == 202
    doc = doc_of(Session, doc_id)
    assert doc.pipeline_error is None and doc.pipeline_step == "finish"
    assert len(txns(Session, doc_id)) == 2
    assert [a for a in alerts(Session, doc_id) if a.type == "pipeline_error"] == []


def test_pipeline_error_message_redacts_api_keys():
    from llm_cassette import KEY_PREFIX

    message = pipeline.safe_error_message(RuntimeError(f"bad key {KEY_PREFIX}-api03-SECRET\nline two"))
    assert message == "RuntimeError: bad key [redacted]"


# ---- 8-11: reprocess, confidence, provenance --------------------------------------

def _snapshot(Session, doc_id):
    rows = [(t.type, t.amount_cents, t.effective_date, t.source_field, t.confidence, t.holding_id)
            for t in txns(Session, doc_id)]
    return sorted(rows), len(alerts(Session, doc_id, open_only=False)), len(alerts(Session, doc_id))


@pytest.mark.parametrize("fixture", ["capital_call_granite", "capital_call_cedar"])
def test_8_reprocess_twice_is_idempotent(env, use_fake, fixture):
    client, Session = env
    fake = use_fake(FakeLLM())
    doc_id = upload_golden(client, fixture)
    first = _snapshot(Session, doc_id)
    calls = fake.call_count

    for _ in range(2):
        assert client.post(f"/documents/{doc_id}/reprocess").status_code == 202
        assert _snapshot(Session, doc_id) == first  # same drafts, no new alert rows
    assert fake.call_count == calls  # classification and extraction were reused
    assert doc_of(Session, doc_id).pipeline_step == "finish"


def test_9_low_confidence_field(env, use_fake):
    client, Session = env
    use_fake(FakeLLM(confidence_override={"total_called_amount": 0.70}))
    doc_id = upload_golden(client, "capital_call_granite")

    [call] = by_type(txns(Session, doc_id))["capital_call"]
    assert call.confidence == 0.70
    assert by_type(txns(Session, doc_id))["fee"][0].confidence == 0.95
    low = [a for a in alerts(Session, doc_id) if a.type == "low_confidence_field"]
    assert len(low) == 1 and "total_called_amount" in low[0].message


def test_10_reprocess_refused_with_posted_transaction(env, use_fake):
    client, Session = env
    fake = use_fake(FakeLLM())
    doc_id = upload_golden(client, "capital_call_granite")
    with Session() as db:
        db.add(Transaction(document_id=doc_id, type="capital_call", amount_cents=1,
                           effective_date=date(2026, 11, 14), status="posted"))
        db.commit()
    calls = fake.call_count
    r = client.post(f"/documents/{doc_id}/reprocess")
    assert r.status_code == 409 and "posted transactions" in r.json()["detail"]
    assert fake.call_count == calls
    assert client.post("/documents/999/reprocess").status_code == 404


@pytest.mark.parametrize("fixture", ["capital_call_granite", "capital_call_cedar", "distribution_granite"])
def test_11_every_draft_says_where_it_came_from(env, use_fake, fixture):
    client, Session = env
    use_fake(FakeLLM())
    doc_id = upload_golden(client, fixture)
    extraction = json.loads(doc_of(Session, doc_id).extraction_json)

    body = client.get(f"/documents/{doc_id}/transactions").json()
    assert body and {t["status"] for t in body} == {"draft"}
    for t in body:
        assert t["source_field"] and t["confidence"] is not None
        name = t["source_field"].split(" ")[0]
        if name.startswith("line_items["):
            page = extraction["line_items"][int(name[11:-1])]["page"]
        else:
            page = extraction[name]["page"]
        assert t["source_page"] == page and page is not None
        assert t["source_quote"]
    queue = client.get("/transactions", params={"status": "draft"}).json()
    assert {t["id"] for t in body} <= {t["id"] for t in queue}
    assert client.get("/transactions", params={"status": "bogus"}).status_code == 422


# ---- 13-14: status and duplicates --------------------------------------------------

def test_13_document_shows_finished_pipeline(env, use_fake):
    client, Session = env
    use_fake(FakeLLM())
    doc_id = upload_golden(client, "capital_call_granite")
    body = client.get(f"/documents/{doc_id}").json()
    assert body["pipeline_step"] == "finish" and body["pipeline_finished_at"] is not None
    assert body["pipeline_error"] is None and body["pipeline_stop_reason"] is None
    assert body["status"] == "needs_review"  # drafts wait for a reviewer; nothing posts here


def test_14_duplicate_upload_never_runs_the_pipeline(env, use_fake, monkeypatch):
    client, Session = env
    use_fake(FakeLLM())
    pdf, _ = GOLDEN_FIXTURES["capital_call_granite"]()
    assert upload(client, pdf).status_code == 202

    fresh = use_fake(FakeLLM())
    runs = []
    monkeypatch.setattr(pipeline, "run_pipeline", lambda *a, **k: runs.append(a))
    r = upload(client, pdf, name="again.pdf")
    assert r.status_code == 409 and r.json()["status"] == "duplicate"
    assert fresh.call_count == 0 and runs == []


def test_upload_returns_before_the_pipeline_runs(env, use_fake, monkeypatch):
    """The 202 body reflects the stored row; the pipeline is scheduled, not inline."""
    client, Session = env
    use_fake(FakeLLM())
    real_run = pipeline.run_pipeline
    scheduled = []
    monkeypatch.setattr(pipeline, "run_pipeline", lambda *a, **k: scheduled.append(a[0]))
    pdf, _ = GOLDEN_FIXTURES["capital_call_granite"]()
    r = upload(client, pdf)
    assert r.status_code == 202 and r.json()["document_status"] == "uploaded"
    assert scheduled == [r.json()["id"]]
    doc = doc_of(Session, r.json()["id"])
    assert (doc.status, doc.pipeline_step) == ("uploaded", "queued")
    assert client.get(f"/documents/{doc.id}").json()["pipeline_finished_at"] is None
    # Now run it, as the background task would, so nothing stays "uploaded".
    real_run(doc.id, Session)
    assert doc_of(Session, doc.id).pipeline_step == "finish"
