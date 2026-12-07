"""Part 7 integration (tests 23-28): matching in the upload pipeline and the match endpoints."""
import copy
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import sessionmaker

import config
from conftest import seed_reference_data
from database import get_db, init_db
from fakes import FakeExtractionClient, extraction_input, validation_clean_expected
from fixtures import make_capital_call_fixture
from main import app
from matching.orchestrator import MATCHING_ALERT_TYPES
from models import Alert, Document, Fund, Holding, Investor, Round, Transaction


@pytest.fixture
def env(tmp_path, storage_tmp, monkeypatch):
    monkeypatch.setattr(config, "TODAY_OVERRIDE", date(2026, 12, 6))
    engine = create_engine(f"sqlite:///{tmp_path / 'match.db'}", connect_args={"check_same_thread": False})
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


def upload(client, fake_extraction, **fields):
    expected = copy.deepcopy(validation_clean_expected("capital_call"))
    expected["fields"].update(fields)
    fake_extraction.client = FakeExtractionClient(tool_input=extraction_input(expected))
    r = client.post("/documents", files={"file": ("notice.pdf", make_capital_call_fixture(), "application/pdf")})
    assert r.status_code == 202
    return r.json()["id"]


def alerts(Session, doc_id, open_only=True):
    with Session() as db:
        q = select(Alert).where(Alert.document_id == doc_id)
        if open_only:
            q = q.where(Alert.resolved_at.is_(None))
        return list(db.scalars(q.order_by(Alert.id)))


def get_doc(Session, doc_id):
    with Session() as db:
        return db.get(Document, doc_id)


def test_23_fully_matched_document(env, fake_extraction):
    client, Session = env
    doc_id = upload(client, fake_extraction)
    doc = get_doc(Session, doc_id)
    assert doc.status == "needs_review" and doc.pipeline_step == "finish"  # drafts wait for review (Part 8)
    assert doc.fund_id and doc.holding_id and doc.round_id and doc.matched_at
    assert alerts(Session, doc_id) == []
    body = client.get(f"/documents/{doc_id}/match").json()
    assert body["match"]["fully_matched"] is True and body["match"]["round_created"] is True
    assert body["match"]["steps"]["investor"]["method"] == "account_number"


def test_24_unknown_fund(env, fake_extraction):
    client, Session = env
    doc_id = upload(client, fake_extraction, fund_name="Cedar Ridge Infrastructure Fund II LP")
    doc = get_doc(Session, doc_id)
    assert doc.status == "needs_review" and doc.holding_id is None and doc.fund_id is None
    open_alerts = alerts(Session, doc_id)
    assert [(a.type, a.severity) for a in open_alerts] == [("fund_unmatched", "warning")]
    assert "Cedar Ridge Infrastructure Fund II LP" in open_alerts[0].message
    assert "score" in open_alerts[0].message


def test_25_rematch_after_holding_created(env, fake_extraction):
    client, Session = env
    # Dana Whitfield IRA holds only Harborview II, not Granite Peak III. (With
    # her real account number, ACC-1004, the notice would be investor_ambiguous.)
    doc_id = upload(client, fake_extraction, investor_name="Dana Whitfield IRA", account_number="ACC-9999")
    assert [a.type for a in alerts(Session, doc_id)] == ["holding_not_found"]
    with Session() as db:
        dana = db.scalar(select(Investor).where(Investor.name == "Dana Whitfield IRA"))
        granite = db.scalar(select(Fund).where(Fund.name == "Granite Peak Capital Partners III"))
        db.add(Holding(investor_id=dana.id, fund_id=granite.id, commitment_cents=100_000_00))
        db.commit()
        holding_id = db.scalar(select(Holding.id).where(Holding.investor_id == dana.id,
                                                        Holding.fund_id == granite.id))
    r = client.post(f"/documents/{doc_id}/match")
    assert r.status_code == 200
    assert r.json()["status"] == "needs_review" and r.json()["holding_id"] == holding_id
    assert alerts(Session, doc_id) == []
    assert alerts(Session, doc_id, open_only=False)[0].resolved_at is not None


def test_26_manual_override(env, fake_extraction):
    client, Session = env
    doc_id = upload(client, fake_extraction, fund_name="Cedar Ridge Infrastructure Fund II LP")
    with Session() as db:
        granite = db.scalar(select(Fund).where(Fund.name == "Granite Peak Capital Partners III"))
        alder = db.scalar(select(Investor).where(Investor.name == "Alder Family Trust"))
        rnd = Round(fund_id=granite.id, round_type="capital_call", round_number=4, notice_date=date(2026, 11, 14))
        db.add(rnd)
        db.commit()
    r = client.post(f"/documents/{doc_id}/match/override",
                    json={"fund_id": granite.id, "investor_id": alder.id, "round_id": rnd.id})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "needs_review" and body["fund_id"] == granite.id and body["holding_id"]
    assert body["round_id"] == rnd.id
    assert body["match"]["method"] == "manual"
    assert body["match"]["previous"]["steps"]["fund"]["status"] == "not_found"
    assert alerts(Session, doc_id) == []


def test_26b_override_without_round_keeps_capital_call_in_review(env, fake_extraction):
    client, Session = env
    doc_id = upload(client, fake_extraction, fund_name="Cedar Ridge Infrastructure Fund II LP")
    with Session() as db:
        granite = db.scalar(select(Fund).where(Fund.name == "Granite Peak Capital Partners III"))
        alder = db.scalar(select(Investor).where(Investor.name == "Alder Family Trust"))
    r = client.post(f"/documents/{doc_id}/match/override",
                    json={"fund_id": granite.id, "investor_id": alder.id})
    assert r.status_code == 200
    body = r.json()
    assert body["holding_id"] and body["round_id"] is None
    assert body["status"] == "needs_review" and body["match"]["fully_matched"] is False
    assert [(a.type, a.severity) for a in alerts(Session, doc_id)] == [("round_unmatched", "warning")]


def test_27_override_refused_with_posted_transactions(env, fake_extraction):
    client, Session = env
    doc_id = upload(client, fake_extraction)
    with Session() as db:
        db.add(Transaction(document_id=doc_id, type="capital_call", amount_cents=1, effective_date=date(2026, 12, 1),
                           status="posted"))
        db.commit()
    assert client.post(f"/documents/{doc_id}/match/override", json={}).status_code == 409
    assert client.post(f"/documents/{doc_id}/match").status_code == 409
    with Session() as db:
        db.execute(delete(Transaction))
        db.commit()


def test_28_rematching_does_not_duplicate_alerts(env, fake_extraction):
    client, Session = env
    doc_id = upload(client, fake_extraction, fund_name="Cedar Ridge Infrastructure Fund II LP")
    for _ in range(2):
        assert client.post(f"/documents/{doc_id}/match").status_code == 200
    open_alerts = [a for a in alerts(Session, doc_id) if a.type in MATCHING_ALERT_TYPES]
    assert [a.type for a in open_alerts] == ["fund_unmatched"]
    # The same finding keeps its open alert: no new rows on a rerun (Part 8 idempotency).
    assert len([a for a in alerts(Session, doc_id, open_only=False) if a.type == "fund_unmatched"]) == 1


def test_get_match_404_before_matching(env):
    client, Session = env
    assert client.get("/documents/999/match").status_code == 404
