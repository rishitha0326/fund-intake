"""Part 4: classification, decision rules, upload hook, retry endpoint. No network:
the autouse fake_llm fixture (conftest.py) supplies a FakeClassifierClient."""
import base64
from datetime import date

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import classifier
import config
import llm
from classifier import (
    CLASSIFY_TOOL,
    MAX_INPUT_CHARS,
    NO_RESULT_REASON,
    SYSTEM_PROMPT,
    ClassificationResult,
    classify_document,
    decide_status,
)
from conftest import seed_reference_data
from database import get_db, init_db
from extraction_text import PageText, extract_pages
from fakes import FakeClassifierClient, text_only_response, tool_use_response
from fixtures import (
    make_capital_account_statement_fixture,
    make_capital_call_fixture,
    make_distribution_fixture,
    make_image_only_pdf,
    make_unsupported_letter_fixture,
)
from main import app
from models import Alert, Document, Transaction


# ---- helpers -----------------------------------------------------------------

@pytest.fixture
def env(tmp_path, storage_tmp):
    engine = create_engine(f"sqlite:///{tmp_path / 'cls.db'}", connect_args={"check_same_thread": False})
    init_db(bind=engine)
    seed_reference_data(engine)  # so the golden fund and investor match (Part 7)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    with TestClient(app, headers={"X-Reviewer": "tester"}) as client:
        yield client, Session
    app.dependency_overrides.clear()
    engine.dispose()


def upload(client, data, name="notice.pdf"):
    return client.post("/documents", files={"file": (name, data, "application/pdf")})


def alerts_for(Session, doc_id, type_=None):
    with Session() as db:
        q = select(Alert).where(Alert.document_id == doc_id)
        if type_:
            q = q.where(Alert.type == type_)
        return list(db.scalars(q))


def get_doc(Session, doc_id) -> Document:
    with Session() as db:
        return db.get(Document, doc_id)


def pages_of(pdf_bytes, tmp_path):
    path = tmp_path / "f.pdf"
    path.write_bytes(pdf_bytes)
    return extract_pages(path)


def connection_error():
    return anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))


# ---- 1-4: fixtures through the upload path -------------------------------------

def test_1_capital_call_high_confidence_is_uploaded_without_alert(env, fake_llm):
    client, Session = env
    fake_llm.client = FakeClassifierClient("capital_call", 0.95, "Requests contribution by due date.")
    r = upload(client, make_capital_call_fixture())

    assert r.status_code == 202
    # 202 before the pipeline runs (Part 8); it then classifies, extracts,
    # validates clean, matches and drafts, and leaves the drafts for review.
    assert r.json()["document_status"] == "uploaded"
    doc = get_doc(Session, r.json()["id"])
    assert (doc.status, doc.doc_type, doc.classification_confidence) == ("needs_review", "capital_call", 0.95)
    assert doc.pipeline_step == "finish"
    assert doc.classification_reason == "Requests contribution by due date."
    assert doc.classified_by_model == "claude-haiku-5-5"
    assert doc.classified_at is not None
    assert alerts_for(Session, doc.id) == []
    # The model saw the notice's text, not the PDF.
    content = fake_llm.client.calls[0]["messages"][0]["content"]
    assert content[0]["type"] == "text" and "CAPITAL CALL NOTICE" in content[0]["text"]


def test_2_distribution_is_uploaded(env, fake_llm):
    client, Session = env
    fake_llm.client = FakeClassifierClient("distribution", 0.93)
    r = upload(client, make_distribution_fixture())

    assert r.status_code == 202
    doc = get_doc(Session, r.json()["id"])
    assert (doc.status, doc.doc_type, doc.pipeline_step) == ("needs_review", "distribution", "finish")
    assert alerts_for(Session, doc.id) == []


def test_3_unsupported_letter_is_rejected_with_one_alert(env, fake_llm):
    client, Session = env
    fake_llm.client = FakeClassifierClient("unsupported", 0.97, "General letter to investors.")
    r = upload(client, make_unsupported_letter_fixture(), name="letter.pdf")

    assert r.status_code == 202  # stored and recorded, then rejected
    doc = get_doc(Session, r.json()["id"])
    assert doc.status == "rejected"
    assert doc.doc_type is None
    assert doc.classification_confidence == 0.97
    alerts = alerts_for(Session, doc.id)
    assert [(a.type, a.severity) for a in alerts] == [("unsupported_document", "warning")]
    assert alerts[0].message == (
        "letter.pdf was not recognized as a capital call, distribution, or capital account "
        "statement. It was not imported."
    )


def test_4_low_confidence_goes_to_review_with_alert(env, fake_llm):
    client, Session = env
    fake_llm.client = FakeClassifierClient("capital_account_statement", 0.6)
    r = upload(client, make_capital_account_statement_fixture(), name="q3.pdf")

    doc = get_doc(Session, r.json()["id"])
    assert (doc.status, doc.doc_type, doc.classification_confidence) == (
        "needs_review", "capital_account_statement", 0.6)
    alerts = alerts_for(Session, doc.id)
    assert [(a.type, a.severity) for a in alerts] == [("low_confidence_classification", "warning")]
    assert "capital_account_statement" in alerts[0].message
    assert "0.60" in alerts[0].message


# ---- 5-6: parsing --------------------------------------------------------------

def test_5_no_tool_use_block_returns_unsupported_zero(tmp_path):
    fake = FakeClassifierClient(response=text_only_response())
    result = classify_document(pages_of(make_capital_call_fixture(), tmp_path), b"%PDF", fake)
    assert result == ClassificationResult("unsupported", 0.0, NO_RESULT_REASON)


@pytest.mark.parametrize("bad", ["invoice", "Capital_Call", "", None, 7])
def test_6_invalid_enum_returns_unsupported_zero(tmp_path, bad):
    fake = FakeClassifierClient(response=tool_use_response(bad, 0.9))
    result = classify_document(pages_of(make_capital_call_fixture(), tmp_path), b"%PDF", fake)
    assert result == ClassificationResult("unsupported", 0.0, NO_RESULT_REASON)


@pytest.mark.parametrize("bad", [1.2, -0.1, "0.9", None, True])
def test_invalid_confidence_returns_unsupported_zero(tmp_path, bad):
    fake = FakeClassifierClient(response=tool_use_response("capital_call", bad))
    result = classify_document(pages_of(make_capital_call_fixture(), tmp_path), b"%PDF", fake)
    assert result == ClassificationResult("unsupported", 0.0, NO_RESULT_REASON)


def test_wrong_tool_name_returns_unsupported_zero(tmp_path):
    fake = FakeClassifierClient(response=tool_use_response("capital_call", 0.9, name="other_tool"))
    assert classify_document(pages_of(make_capital_call_fixture(), tmp_path), b"%PDF", fake).confidence == 0.0


def test_long_reason_is_truncated_to_200_chars(tmp_path):
    fake = FakeClassifierClient("capital_call", 0.9, reason="x" * 500)
    result = classify_document(pages_of(make_capital_call_fixture(), tmp_path), b"%PDF", fake)
    assert len(result.reason) == 200


# ---- 7: decision rules ---------------------------------------------------------

def test_7_threshold_boundary():
    assert decide_status(ClassificationResult("distribution", 0.8, "r"), 0.8) == ("uploaded", None)
    status, alert = decide_status(ClassificationResult("distribution", 0.79, "r"), 0.8)
    assert status == "needs_review"
    assert alert.type == "low_confidence_classification" and alert.severity == "warning"


def test_decide_status_unsupported_ignores_confidence():
    status, alert = decide_status(ClassificationResult("unsupported", 0.99, "r"), 0.8, filename="a.pdf")
    assert status == "rejected"
    assert (alert.type, alert.severity) == ("unsupported_document", "warning")
    assert alert.message.startswith("a.pdf was not recognized")


def test_decide_status_threshold_defaults_to_config(monkeypatch):
    monkeypatch.setattr(config, "CLASSIFICATION_THRESHOLD", 0.9)
    assert decide_status(ClassificationResult("capital_call", 0.85, "r"))[0] == "needs_review"
    monkeypatch.setattr(config, "CLASSIFICATION_THRESHOLD", 0.5)
    assert decide_status(ClassificationResult("capital_call", 0.6, "r"))[0] == "uploaded"


# ---- 8: API failure during upload ----------------------------------------------

@pytest.mark.parametrize("error", [
    connection_error(),
    anthropic.InternalServerError(
        "overloaded", response=httpx.Response(500, request=httpx.Request("POST", "https://x")), body=None),
])
def test_8_classifier_api_error_keeps_document_for_review(env, fake_llm, storage_tmp, error):
    client, Session = env
    fake_llm.client = FakeClassifierClient(error=error)
    r = upload(client, make_capital_call_fixture())

    assert r.status_code == 202
    assert r.json()["status"] == "created"
    assert r.json()["document_status"] == "uploaded"  # the pipeline runs after the response
    doc = get_doc(Session, r.json()["id"])
    assert doc.status == "needs_review"
    assert doc.classification_confidence is None and doc.classified_at is None
    alerts = alerts_for(Session, doc.id)
    assert [(a.type, a.severity) for a in alerts] == [("classification_failed", "error")]
    assert len([p for p in storage_tmp.rglob("*.pdf")]) == 1  # file not rolled back
    assert client.get(f"/documents/{doc.id}/pages").json()  # pages kept


def test_missing_api_key_keeps_document_for_review(env, fake_llm, monkeypatch):
    """The real get_client raises before any SDK client is built."""
    client, Session = env
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", None)
    monkeypatch.setattr(llm, "get_client", fake_llm.real_get_client)
    r = upload(client, make_capital_call_fixture())
    assert r.status_code == 202
    assert get_doc(Session, r.json()["id"]).status == "needs_review"
    alert = alerts_for(Session, r.json()["id"], "classification_failed")[0]
    assert "ANTHROPIC_API_KEY is not set" in alert.message


# ---- 9-10: retry endpoint ------------------------------------------------------

def test_9_retry_refused_for_completed_document(env, fake_llm):
    client, Session = env
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    with Session() as db:
        db.get(Document, doc_id).status = "completed"
        db.commit()
    before = fake_llm.client.call_count

    r = client.post(f"/documents/{doc_id}/classify")
    assert r.status_code == 409
    assert fake_llm.client.call_count == before


def test_10_retry_reclassifies_needs_review_document(env, fake_llm):
    client, Session = env
    fake_llm.client = FakeClassifierClient("distribution", 0.6)
    doc_id = upload(client, make_distribution_fixture()).json()["id"]
    assert get_doc(Session, doc_id).status == "needs_review"

    fake_llm.client = FakeClassifierClient("distribution", 0.92, "Net distribution to investor.")
    r = client.post(f"/documents/{doc_id}/classify")

    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "needs_review"  # reclassified, extracted, validated clean, drafted
    assert body["doc_type"] == "distribution"
    assert body["classification_confidence"] == 0.92
    doc = get_doc(Session, doc_id)
    assert doc.classification_confidence == 0.92
    assert doc.classification_reason == "Net distribution to investor."
    # The low-confidence alert it replaced is resolved.
    low = alerts_for(Session, doc_id, "low_confidence_classification")
    assert len(low) == 1 and low[0].resolved_at is not None


def test_retry_after_failed_classification(env, fake_llm):
    client, Session = env
    fake_llm.client = FakeClassifierClient(error=connection_error())
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]

    fake_llm.client = FakeClassifierClient("capital_call", 0.95)
    r = client.post(f"/documents/{doc_id}/classify")
    assert r.json()["status"] == "needs_review" and get_doc(Session, doc_id).pipeline_step == "finish"
    assert all(a.resolved_at is not None for a in alerts_for(Session, doc_id, "classification_failed"))


@pytest.mark.parametrize("status", ["uploaded", "processing"])
def test_retry_refused_while_the_pipeline_owns_the_document(env, status):
    """After Part 8 a finished document is needs_review; uploaded and processing
    only occur while the pipeline is running, and those are refused."""
    client, Session = env
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    with Session() as db:
        db.get(Document, doc_id).status = status
        db.commit()
    assert client.post(f"/documents/{doc_id}/classify").status_code == 409


def test_retry_refused_when_document_has_posted_transactions(env, fake_llm):
    client, Session = env
    fake_llm.client = FakeClassifierClient("capital_call", 0.5)
    doc_id = upload(client, make_capital_call_fixture()).json()["id"]
    with Session() as db:
        db.add(Transaction(document_id=doc_id, type="capital_call", amount_cents=100,
                           effective_date=date(2026, 12, 1), status="posted"))
        db.commit()
    r = client.post(f"/documents/{doc_id}/classify")
    assert r.status_code == 409
    assert "posted" in r.json()["detail"]


def test_retry_missing_document_is_404(env):
    client, _ = env
    assert client.post("/documents/999/classify").status_code == 404


# ---- 11: duplicates ------------------------------------------------------------

def test_11_duplicate_upload_never_reaches_classifier(env, fake_llm):
    client, _ = env
    pdf = make_capital_call_fixture()
    assert upload(client, pdf).status_code == 202
    fake_llm.client = FakeClassifierClient()
    fake_llm.get_client_calls = 0

    r = upload(client, pdf, name="again.pdf")
    assert r.status_code == 409
    assert fake_llm.client.call_count == 0
    assert fake_llm.get_client_calls == 0


# ---- request shape -------------------------------------------------------------

def test_request_uses_haiku_forced_tool_and_schema(tmp_path):
    fake = FakeClassifierClient()
    classify_document(pages_of(make_capital_call_fixture(), tmp_path), b"%PDF", fake)
    req = fake.calls[0]
    assert req["model"] == "claude-haiku-5-5"
    assert req["system"] == SYSTEM_PROMPT
    assert req["tools"] == [CLASSIFY_TOOL]
    assert req["tool_choice"] == {"type": "tool", "name": "classify_document"}
    assert "temperature" not in req
    schema = CLASSIFY_TOOL["input_schema"]
    assert schema["properties"]["doc_type"]["enum"] == [
        "capital_call", "distribution", "capital_account_statement", "unsupported"]
    assert schema["properties"]["reason"]["maxLength"] == 200


def test_input_is_first_two_pages_truncated_to_6000_chars():
    pages = [PageText(i, f"P{i} " + "a" * 5000, 5003, True) for i in (1, 2, 3)]
    content = classifier.build_content(pages, b"%PDF")
    text = content[0]["text"]
    assert "P1 " in text and "P2 " in text and "P3 " not in text
    body = text.split("<document>\n", 1)[1].split("\n</document>", 1)[0]
    assert len(body) == MAX_INPUT_CHARS


def test_scanned_pdf_is_sent_as_base64_document(tmp_path):
    pdf = make_image_only_pdf(2)
    fake = FakeClassifierClient()
    classify_document(pages_of(pdf, tmp_path), pdf, fake)
    block = fake.calls[0]["messages"][0]["content"][0]
    assert block["type"] == "document"
    assert block["source"]["media_type"] == "application/pdf"
    assert base64.standard_b64decode(block["source"]["data"]) == pdf


def test_real_get_client_raises_clear_error_without_key(fake_llm, monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    with pytest.raises(llm.MissingAPIKeyError, match="ANTHROPIC_API_KEY"):
        fake_llm.real_get_client()
