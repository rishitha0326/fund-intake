"""Part 6 integration (tests 27-31): validation after extraction, alerts, status, endpoints."""
import copy
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import config
from conftest import seed_reference_data
from database import get_db, init_db
from fakes import FakeExtractionClient, extraction_input, validation_clean_expected
from fixtures import make_capital_call_fixture
from main import app
from models import Alert, Document, Transaction
from services import validation_alert_types


@pytest.fixture
def env(tmp_path, storage_tmp, monkeypatch):
    monkeypatch.setattr(config, "TODAY_OVERRIDE", date(2026, 12, 6))
    engine = create_engine(f"sqlite:///{tmp_path / 'val.db'}", connect_args={"check_same_thread": False})
    init_db(bind=engine)
    seed_reference_data(engine)  # so the golden fund and investor match (Part 7)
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


def capital_call_input(**field_values):
    """A record_extraction tool input for the clean capital call, with fields changed."""
    expected = copy.deepcopy(validation_clean_expected("capital_call"))
    expected["fields"].update(field_values)
    return extraction_input(expected)


def upload_with(client, fake_extraction, tool_input):
    fake_extraction.client = FakeExtractionClient(tool_input=tool_input)
    r = client.post("/documents", files={"file": ("notice.pdf", make_capital_call_fixture(), "application/pdf")})
    assert r.status_code == 202
    return r.json()["id"]


def validation_alerts(Session, doc_id, open_only=False):
    with Session() as db:
        q = select(Alert).where(Alert.document_id == doc_id, Alert.type.in_(validation_alert_types()))
        if open_only:
            q = q.where(Alert.resolved_at.is_(None))
        return list(db.scalars(q.order_by(Alert.id)))


def get_doc(Session, doc_id):
    with Session() as db:
        return db.get(Document, doc_id)


def test_27_error_findings_go_to_review_with_one_alert_each(env, fake_extraction):
    client, Session = env
    doc_id = upload_with(client, fake_extraction,
                         capital_call_input(due_date="2026-11-01",
                                            total_called_amount="99999.00"))
    doc = get_doc(Session, doc_id)
    assert doc.status == "needs_review"
    report = json.loads(doc.validation_json)
    assert report["has_errors"] is True and doc.validated_at is not None
    errors = [f for f in report["findings"] if f["severity"] == "error"]
    assert {f["code"] for f in errors} == {"due_before_notice", "call_total_mismatch"}

    alerts = validation_alerts(Session, doc_id)
    assert sorted((a.type, a.severity) for a in alerts) == sorted((f["code"], "error") for f in errors)
    by_type = {a.type: a for a in alerts}
    assert "due_date" in by_type["due_before_notice"].message
    assert "total_called_amount" in by_type["call_total_mismatch"].message

    body = client.get(f"/documents/{doc_id}/validation").json()
    assert body["validation"] == report and body["status"] == "needs_review"


def test_28_warnings_only_do_not_block_drafts(env, fake_extraction):
    client, Session = env
    tool_input = capital_call_input()
    tool_input["account_number"]["confidence"] = 0.6
    tool_input["commitment_amount"]["value"] = "90000.00"  # below the 100,000 call
    doc_id = upload_with(client, fake_extraction, tool_input)

    # Warnings do not stop the pipeline: it drafts and leaves the document for review (Part 8).
    doc = get_doc(Session, doc_id)
    assert (doc.status, doc.pipeline_step, doc.pipeline_error) == ("needs_review", "finish", None)
    alerts = validation_alerts(Session, doc_id)
    assert sorted(a.type for a in alerts) == ["commitment_exceeded", "low_confidence_field"]
    assert {a.severity for a in alerts} == {"warning"}


def test_29_clean_document_has_no_validation_alerts(env, fake_extraction):
    client, Session = env
    doc_id = upload_with(client, fake_extraction, capital_call_input())
    doc = get_doc(Session, doc_id)
    assert doc.status == "needs_review" and doc.pipeline_step == "finish"
    assert json.loads(doc.validation_json) == {"findings": [], "has_errors": False, "needs_review": False}
    assert validation_alerts(Session, doc_id) == []
    assert client.get(f"/documents/{doc_id}").json()["validation"]["findings"] == []


def test_30_revalidate_after_fixing_the_extraction(env, fake_extraction):
    client, Session = env
    doc_id = upload_with(client, fake_extraction, capital_call_input(total_called_amount="99999.00"))
    assert get_doc(Session, doc_id).status == "needs_review"
    assert [a.type for a in validation_alerts(Session, doc_id, open_only=True)] == ["call_total_mismatch"]

    with Session() as db:  # a reviewer corrects the stored total
        doc = db.get(Document, doc_id)
        stored = json.loads(doc.extraction_json)
        stored["total_called_amount"]["value"] = "100000.00"
        doc.extraction_json = json.dumps(stored)
        db.commit()

    r = client.post(f"/documents/{doc_id}/validate")
    assert r.status_code == 200
    assert r.json()["status"] == "needs_review" and r.json()["validation"]["findings"] == []
    assert validation_alerts(Session, doc_id, open_only=True) == []
    [old] = validation_alerts(Session, doc_id)
    assert old.resolved_at is not None  # resolved, not deleted


def test_revalidate_leaves_other_alerts_alone(env, fake_extraction):
    client, Session = env
    doc_id = upload_with(client, fake_extraction, capital_call_input(total_called_amount="99999.00"))
    with Session() as db:
        db.add(Alert(type="duplicate_document", severity="warning", document_id=doc_id, message="dup"))
        db.commit()
    client.post(f"/documents/{doc_id}/validate")
    with Session() as db:
        dup = db.scalar(select(Alert).where(Alert.type == "duplicate_document"))
        assert dup.resolved_at is None
    # The unchanged error keeps its one open alert (no new row on a rerun, Part 8).
    assert [a.resolved_at is None for a in validation_alerts(Session, doc_id)] == [True]


def test_31_validate_refused_with_posted_transactions(env, fake_extraction):
    client, Session = env
    doc_id = upload_with(client, fake_extraction, capital_call_input())
    with Session() as db:
        db.add(Transaction(document_id=doc_id, type="capital_call", amount_cents=10_000_000,
                           effective_date=date(2026, 12, 1), status="posted"))
        db.commit()
    r = client.post(f"/documents/{doc_id}/validate")
    assert r.status_code == 409
    assert "posted transactions" in r.json()["detail"]


def test_validate_endpoints_404_and_409(env, fake_extraction, fake_llm):
    from fakes import FakeClassifierClient
    from fixtures import make_unsupported_letter_fixture

    client, _ = env
    assert client.post("/documents/999/validate").status_code == 404
    assert client.get("/documents/999/validation").status_code == 404
    fake_llm.client = FakeClassifierClient("unsupported", 0.97)
    r = client.post("/documents", files={"file": ("l.pdf", make_unsupported_letter_fixture(), "application/pdf")})
    doc_id = r.json()["id"]
    assert client.post(f"/documents/{doc_id}/validate").status_code == 409  # nothing extracted
    assert client.get(f"/documents/{doc_id}/validation").status_code == 404
