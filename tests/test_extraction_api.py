"""Extraction wired into registration, and POST /documents/{id}/extract (Part 5, Step 10)."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import storage
from conftest import seed_reference_data
from database import get_db, init_db
from extractor import EXTRACTION_PROMPT_VERSION
from fakes import FakeClassifierClient, FakeExtractionClient
from fixtures import GOLDEN_FIXTURES, make_capital_call_fixture, make_unsupported_letter_fixture
from llm_cassette import CassetteMissing
from main import app
from models import Alert, Document, Transaction


@pytest.fixture
def env(tmp_path, storage_tmp):
    engine = create_engine(f"sqlite:///{tmp_path / 'ext.db'}", connect_args={"check_same_thread": False})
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


def upload(client, pdf, name="notice.pdf"):
    return client.post("/documents", files={"file": (name, pdf, "application/pdf")})


def get_doc(Session, doc_id):
    with Session() as db:
        return db.get(Document, doc_id)


def alerts(Session, doc_id, type_):
    with Session() as db:
        return list(db.scalars(select(Alert).where(Alert.document_id == doc_id, Alert.type == type_)))


def test_uploaded_document_is_extracted_and_stored(env, fake_extraction):
    client, Session = env
    r = upload(client, make_capital_call_fixture())
    assert r.status_code == 202 and r.json()["document_status"] == "uploaded"
    doc = get_doc(Session, r.json()["id"])
    stored = json.loads(doc.extraction_json)
    assert stored["total_called_amount"]["value"] == "106250.00"
    assert doc.extraction_model == "claude-sonnet-5-5"
    assert doc.extraction_prompt_version == EXTRACTION_PROMPT_VERSION
    assert doc.extracted_at is not None
    assert len(fake_extraction.client.calls) == 1

    body = client.get(f"/documents/{doc.id}").json()
    assert body["extraction"]["investor_name"]["value"] == "Alder Family Trust"
    assert body["extraction_prompt_version"] == EXTRACTION_PROMPT_VERSION


def test_real_replay_client_extracts_golden_upload(env, fake_extraction):
    """No fake: the upload path reads the recorded cassette for this fixture."""
    fake_extraction.use_real()
    client, Session = env
    pdf, expected = GOLDEN_FIXTURES["capital_call_granite"]()
    r = upload(client, pdf)
    doc = get_doc(Session, r.json()["id"])
    assert json.loads(doc.extraction_json)["due_date"]["value"] == expected["fields"]["due_date"]
    # The recorded total includes the fee (106,250 = 100,000 + 6,250), which
    # call_total_mismatch accepts, so the real extraction validates clean.
    assert doc.status == "needs_review" and doc.pipeline_step == "finish"
    assert json.loads(doc.validation_json)["findings"] == []


def test_missing_cassette_keeps_document_for_review(env, fake_extraction):
    client, Session = env
    fake_extraction.client = FakeExtractionClient(error=CassetteMissing("/tmp/x.json"))
    r = upload(client, make_capital_call_fixture())
    assert r.status_code == 202
    doc = get_doc(Session, r.json()["id"])
    assert doc.status == "needs_review"
    assert doc.extraction_json is None
    assert storage.absolute_path(doc.storage_path).is_file()
    [alert] = alerts(Session, doc.id, "extraction_failed")
    assert alert.severity == "error" and "CassetteMissing" in alert.message


def test_invalid_output_twice_goes_to_review(env, fake_extraction):
    client, Session = env
    fake_extraction.client = FakeExtractionClient(tool_input={"fund_name": "not a field"})
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    assert get_doc(Session, doc_id).status == "needs_review"
    assert len(fake_extraction.client.calls) == 2  # one retry
    assert len(alerts(Session, doc_id, "extraction_failed")) == 1


def test_rejected_and_review_documents_are_not_extracted(env, fake_llm, fake_extraction):
    client, Session = env
    fake_llm.client = FakeClassifierClient("unsupported", 0.97)
    upload(client, make_unsupported_letter_fixture(), name="letter.pdf")
    fake_llm.client = FakeClassifierClient("capital_call", 0.5)
    upload(client, make_capital_call_fixture(), name="low.pdf")
    assert fake_extraction.client.calls == []


def test_extract_endpoint_retries_and_restores_status(env, fake_extraction):
    client, Session = env
    fake_extraction.client = FakeExtractionClient(error=RuntimeError("boom"))
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    assert get_doc(Session, doc_id).status == "needs_review"

    fake_extraction.client = FakeExtractionClient()
    r = client.post(f"/documents/{doc_id}/extract")
    assert r.status_code == 200
    body = r.json()
    assert body["skipped"] is False and body["status"] == "needs_review"
    assert get_doc(Session, doc_id).pipeline_step == "finish"
    assert body["extraction"]["round_number"]["value"] == 4
    [alert] = alerts(Session, doc_id, "extraction_failed")
    assert alert.resolved_at is not None


def test_extract_endpoint_skips_same_prompt_version(env, fake_extraction):
    client, Session = env
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    r = client.post(f"/documents/{doc_id}/extract")
    assert r.status_code == 200 and r.json()["skipped"] is True
    assert len(fake_extraction.client.calls) == 1  # only the upload


def test_extract_endpoint_reruns_for_new_prompt_version(env, fake_extraction):
    client, Session = env
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    with Session() as db:
        db.get(Document, doc_id).extraction_prompt_version = "older"
        db.commit()
    r = client.post(f"/documents/{doc_id}/extract")
    assert r.json()["skipped"] is False
    assert get_doc(Session, doc_id).extraction_prompt_version == EXTRACTION_PROMPT_VERSION


def test_extract_endpoint_refused_with_posted_transactions(env):
    client, Session = env
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    with Session() as db:
        db.add(Transaction(document_id=doc_id, type="capital_call", amount_cents=100,
                           effective_date=date(2026, 12, 1), status="posted"))
        db.commit()
    r = client.post(f"/documents/{doc_id}/extract")
    assert r.status_code == 409 and "posted" in r.json()["detail"]


def test_extract_endpoint_refused_for_rejected_document(env, fake_llm):
    client, _ = env
    fake_llm.client = FakeClassifierClient("unsupported", 0.97)
    doc_id = upload(client, make_unsupported_letter_fixture()).json()["id"]
    assert client.post(f"/documents/{doc_id}/extract").status_code == 409


def test_extract_endpoint_404s(env):
    client, Session = env
    assert client.post("/documents/999/extract").status_code == 404
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    storage.absolute_path(get_doc(Session, doc_id).storage_path).unlink()
    with Session() as db:
        db.get(Document, doc_id).extraction_prompt_version = "older"
        db.commit()
    assert client.post(f"/documents/{doc_id}/extract").status_code == 404
