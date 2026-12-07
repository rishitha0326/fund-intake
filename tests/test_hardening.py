"""Part 15: usage logging, timeouts and retries, interrupted documents, and the
security checks (500 bodies, X-Reviewer on every write, posted rows immutable,
upload limits, CORS)."""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import config
import llm
import usage
from conftest import seed_reference_data, without_reviewer
from database import get_db, init_db
from fakes import SequenceClient, extraction_input, extraction_response
from fakes_llm import FakeLLM, golden_expected
from fixtures import GOLDEN_FIXTURES
from main import app
from models import Alert, Document, Statement, Transaction

# Captured at import, before the autouse fake_llm fixture blocks the real constructor.
REAL_LLM_INIT = llm.LLMClient.__init__
KEY_PREFIX = "sk-" + "ant"


@pytest.fixture
def env(tmp_path, storage_tmp, monkeypatch, fake_llm, fake_extraction):
    monkeypatch.setattr(config, "TODAY_OVERRIDE", date(2026, 12, 6))
    engine = create_engine(f"sqlite:///{tmp_path / 'hardening.db'}", connect_args={"check_same_thread": False})
    init_db(bind=engine)
    seed_reference_data(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    fake = FakeLLM()
    fake_llm.client = fake
    fake_extraction.client = fake
    app.dependency_overrides[get_db] = _db
    yield TestClient(app, headers={"X-Reviewer": "tester"}), Session
    app.dependency_overrides.clear()


def upload_golden(client, fixture: str) -> int:
    pdf, _ = GOLDEN_FIXTURES[fixture]()
    r = client.post("/documents", files={"file": (f"{fixture}.pdf", pdf, "application/pdf")})
    assert r.status_code == 202, r.text
    return r.json()["id"]


def usage_entries(Session, doc_id) -> list[dict]:
    with Session() as db:
        raw = db.get(Document, doc_id).model_usage_json
    return json.loads(raw) if raw else []


# ---- Step 1: usage logging -------------------------------------------------------------

class Clock:
    def __init__(self, *times):
        self.times = list(times)

    def __call__(self):
        return self.times.pop(0)


def response_with_usage(model="claude-haiku-5-5", inp=1200, out=80):
    return SimpleNamespace(model=model, content=[], stop_reason="end_turn",
                           usage=SimpleNamespace(input_tokens=inp, output_tokens=out))


def test_recorder_stores_counts_latency_and_no_content():
    inner = SequenceClient(response_with_usage())
    rec = usage.UsageRecorder(inner, usage.classify_steps, clock=Clock(10.0, 10.25))
    rec.create_message(model="claude-haiku-5-5", messages=[{"role": "user", "content": "SECRET PAGE TEXT"}])
    [entry] = rec.entries
    assert entry["step"] == "classify"
    assert entry["model"] == "claude-haiku-5-5"
    assert (entry["input_tokens"], entry["output_tokens"], entry["latency_ms"]) == (1200, 80, 250)
    assert entry["replayed"] is False
    assert set(entry) == {"step", "model", "input_tokens", "output_tokens", "cache_creation_input_tokens",
                          "cache_read_input_tokens", "latency_ms", "replayed", "at"}
    assert "SECRET" not in json.dumps(rec.entries)


def test_recorder_names_the_repair_call_and_records_failures():
    inner = SequenceClient(response_with_usage("claude-sonnet-5-5"), RuntimeError("boom"))
    rec = usage.UsageRecorder(inner, usage.extract_steps, clock=Clock(0, 1, 2, 2.5))
    rec.create_message(model="claude-sonnet-5-5")
    with pytest.raises(RuntimeError):
        rec.create_message(model="claude-sonnet-5-5")
    assert [e["step"] for e in rec.entries] == ["extract", "extract_repair"]
    assert rec.entries[1]["error"] == "RuntimeError"
    assert rec.entries[1]["input_tokens"] is None and rec.entries[1]["latency_ms"] == 500


def test_recorder_marks_replayed_cassette_calls():
    replay = SimpleNamespace(mode="replay", create_message=lambda **_: response_with_usage())
    rec = usage.UsageRecorder(replay, usage.classify_steps)
    rec.create_message(model="claude-haiku-5-5")
    assert rec.entries[0]["replayed"] is True


def test_upload_stores_classify_and_extract_usage(env):
    client, Session = env
    doc_id = upload_golden(client, "capital_call_granite")
    entries = usage_entries(Session, doc_id)
    assert [e["step"] for e in entries] == ["classify", "extract"]
    assert entries[1]["input_tokens"] == 10 and entries[1]["output_tokens"] == 5  # fakes.extraction_response
    # A reprocess appends its own calls (extraction is skipped: same prompt version).
    client.post(f"/documents/{doc_id}/reprocess")
    assert [e["step"] for e in usage_entries(Session, doc_id)] == ["classify", "extract"]


def test_extraction_retry_is_logged_as_extract_repair(env, fake_extraction):
    client, Session = env
    good = extraction_input(golden_expected("capital_call_granite"))
    fake_extraction.client = SequenceClient(extraction_response({"bad": "input"}), extraction_response(good))
    doc_id = upload_golden(client, "capital_call_granite")
    assert [e["step"] for e in usage_entries(Session, doc_id)] == ["classify", "extract", "extract_repair"]


def test_failed_classification_still_logs_the_call(env, fake_llm):
    client, Session = env
    fake_llm.client = FakeLLM(classify_error=RuntimeError("down"))
    doc_id = upload_golden(client, "capital_call_granite")
    [entry] = usage_entries(Session, doc_id)
    assert entry["step"] == "classify" and entry["error"] == "RuntimeError"


def _seed_usage(Session, entries_by_doc: list[list[dict]]):
    with Session() as db:
        docs = db.scalars(select(Document).order_by(Document.id)).all()
        for doc, entries in zip(docs, entries_by_doc):
            doc.model_usage_json = json.dumps(entries)
        db.commit()


def entry(step, model, inp, out, ms, at="2026-12-06T10:00:00+00:00", replayed=False):
    return {"step": step, "model": model, "input_tokens": inp, "output_tokens": out, "latency_ms": ms,
            "replayed": replayed, "at": at}


def test_usage_pipeline_totals_by_step_with_hand_calculated_cost(env):
    client, Session = env
    upload_golden(client, "capital_call_granite")
    upload_golden(client, "statement_granite")
    _seed_usage(Session, [
        [entry("classify", "claude-haiku-5-5", 1000, 100, 400),
         entry("extract", "claude-sonnet-5-5", 3000, 800, 9000),
         entry("extract_repair", "claude-sonnet-5-5", 3500, 700, 7000)],
        [entry("classify", "claude-haiku-5-5", 2000, 100, 600, replayed=True),
         entry("extract", "claude-sonnet-5-5", 1000, 200, 5000, at="2026-11-30T09:00:00+00:00")],
    ])
    body = client.get("/usage/pipeline").json()
    assert body["documents"] == 2
    assert list(body["by_step"]) == ["classify", "extract", "extract_repair"]
    c = body["by_step"]["classify"]
    assert (c["calls"], c["input_tokens"], c["output_tokens"], c["median_latency_ms"]) == (2, 3000, 200, 500)
    assert (c["live_calls"], c["replayed_calls"]) == (1, 1)
    # Haiku: 3000 * 0.10 / 1e6 + 200 * 0.50 / 1e6 = 0.0003 + 0.0001
    assert c["estimated_cost_usd"] == "0.000400"
    assert c["estimated_cost_usd_live_calls"] == "0.000150"  # 1000 * 0.10/1e6 + 100 * 0.50/1e6
    e = body["by_step"]["extract"]
    # Sonnet: 4000 * 2/1e6 + 1000 * 10/1e6 = 0.008 + 0.010
    assert (e["calls"], e["median_latency_ms"], e["estimated_cost_usd"]) == (2, 7000, "0.018000")
    # Repair: 3500 * 2/1e6 + 700 * 10/1e6 = 0.007 + 0.007
    assert body["by_step"]["extract_repair"]["estimated_cost_usd"] == "0.014000"
    assert body["total"]["estimated_cost_usd"] == "0.032400"
    assert body["estimated_cost_usd_per_document"] == "0.016200"
    assert body["prices"]["checked_on"] == "2026-12-06"

    since = client.get("/usage/pipeline?since=2026-12-01").json()
    assert since["by_step"]["extract"]["calls"] == 1 and since["total"]["calls"] == 4
    assert client.get("/usage/pipeline?since=12/01/2026").status_code == 422


def test_usage_summary_has_pipeline_and_chat_side_by_side(env):
    client, _ = env
    body = client.get("/usage/summary?since=2026-12-01").json()
    assert set(body) == {"since", "pipeline", "chat", "prices"}
    assert body["pipeline"]["total"]["calls"] == 0 and body["chat"]["turns"] == 0
    assert client.get("/chat/usage").status_code == 200  # Part 13 endpoint kept
    assert client.get("/usage/summary?since=bad").status_code == 422


# ---- Step 2: timeouts, retries, interrupted documents ------------------------------------

def test_every_model_client_uses_the_config_timeout_and_no_sdk_retries(monkeypatch):
    built = []
    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: built.append(kw) or SimpleNamespace())
    monkeypatch.setattr(config, "MODEL_TIMEOUT_SECONDS", 60.0)
    pipeline_client = object.__new__(llm.LLMClient)
    REAL_LLM_INIT(pipeline_client, api_key="test")
    assert built[-1]["timeout"] == 60.0 and built[-1]["max_retries"] == 0 and pipeline_client.retry_once

    from agent import client as chat_client
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(llm.LLMClient, "__init__", REAL_LLM_INIT)
    chat = chat_client.real_client()
    assert built[-1]["timeout"] == 60.0 and built[-1]["max_retries"] == 0
    assert chat.retry_once is False  # agent.loop._call_model retries once itself
    assert config.CHAT_RETRY_DELAY_SECONDS == config.MODEL_RETRY_DELAY_SECONDS == 2.0


def test_call_with_retry_retries_once_after_two_seconds():
    import anthropic
    import httpx
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    sleeps, calls = [], []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise anthropic.APIConnectionError(request=req)
        return "ok"

    assert llm.call_with_retry(flaky, sleep=sleeps.append) == "ok"
    assert (len(calls), sleeps) == (2, [2.0])

    def always_down():
        calls.append(1)
        raise anthropic.InternalServerError("down", response=httpx.Response(529, request=req), body=None)

    calls.clear(); sleeps.clear()
    with pytest.raises(anthropic.InternalServerError):
        llm.call_with_retry(always_down, sleep=sleeps.append)
    assert (len(calls), sleeps) == (2, [2.0])

    def bad_request():
        calls.append(1)
        raise anthropic.BadRequestError("bad", response=httpx.Response(400, request=req), body=None)

    calls.clear(); sleeps.clear()
    with pytest.raises(anthropic.BadRequestError):
        llm.call_with_retry(bad_request, sleep=sleeps.append)
    assert (len(calls), sleeps) == (1, [])


def _stuck_doc(Session, status="uploaded", minutes_old=30, finished=False, step="classify"):
    from recovery import _utc_naive
    with Session() as db:
        doc = Document(sha256=f"{status}{minutes_old}{finished}".ljust(64, "0"), filename="stuck.pdf",
                       status=status, pipeline_step=step,
                       created_at=_utc_naive(datetime.now(timezone.utc)) - timedelta(minutes=minutes_old))
        if finished:
            doc.pipeline_finished_at = datetime.now(timezone.utc)
        db.add(doc)
        db.commit()
        return doc.id


def test_find_stuck_lists_only_old_unfinished_documents_and_changes_nothing(env):
    from recovery import find_stuck
    _, Session = env
    old = _stuck_doc(Session, "uploaded", 30)
    old_processing = _stuck_doc(Session, "processing", 11)
    _stuck_doc(Session, "uploaded", 5)                    # too recent
    _stuck_doc(Session, "uploaded", 30, finished=True)    # finished
    _stuck_doc(Session, "needs_review", 30)               # not mid-pipeline
    with Session() as db:
        assert [d.id for d in find_stuck(db)] == [old, old_processing]
        assert db.get(Document, old).status == "uploaded"
        assert db.scalars(select(Alert)).all() == []


def test_startup_marks_interrupted_documents(env, monkeypatch):
    import main
    _, Session = env
    old = _stuck_doc(Session, "processing", 45, step="extract_fields")
    recent = _stuck_doc(Session, "uploaded", 2)
    monkeypatch.setattr(main, "SessionLocal", Session)
    assert main.recover_interrupted() == [old]
    assert main.recover_interrupted() == []  # idempotent: the document is no longer stuck
    with Session() as db:
        doc = db.get(Document, old)
        assert doc.status == "needs_review"
        assert doc.pipeline_error == "Interrupted before finishing. Reprocess to retry."
        assert doc.pipeline_finished_at is not None
        [alert] = db.scalars(select(Alert).where(Alert.document_id == old)).all()
        assert (alert.type, alert.severity) == ("pipeline_interrupted", "error")
        assert "extract_fields" in alert.message and alert.resolved_at is None
        assert db.get(Document, recent).status == "uploaded"


def test_reprocess_after_interruption_resolves_the_interrupted_alert(env, monkeypatch):
    """Review UX pass: "Reprocess to retry" must actually clear the blocker. A finished
    rerun resolves the pipeline_interrupted error, so the drafts can be approved."""
    import main
    from recovery import _utc_naive
    client, Session = env
    doc_id = upload_golden(client, "capital_call_granite")
    with Session() as db:  # simulate a server stop mid-run
        doc = db.get(Document, doc_id)
        doc.status, doc.pipeline_step, doc.pipeline_finished_at = "processing", "extract_fields", None
        doc.created_at = _utc_naive(datetime.now(timezone.utc)) - timedelta(minutes=30)
        db.commit()
    monkeypatch.setattr(main, "SessionLocal", Session)
    assert main.recover_interrupted() == [doc_id]
    assert [a["type"] for a in client.get(f"/alerts?document_id={doc_id}").json()] == ["pipeline_interrupted"]

    assert client.post(f"/documents/{doc_id}/reprocess").status_code == 202
    assert client.get(f"/alerts?document_id={doc_id}").json() == []
    review = client.get(f"/documents/{doc_id}/review").json()
    assert review["pipeline_error"] is None and review["can_approve_all"] is True
    assert client.post(f"/documents/{doc_id}/approve-all").json()["document_status"] == "completed"


def test_startup_runs_on_app_start(env, monkeypatch):
    import main
    calls = []
    monkeypatch.setattr(main, "recover_interrupted", lambda: calls.append(1) or [])
    monkeypatch.setattr(main, "init_db", lambda: None)
    with TestClient(app):
        pass
    assert calls == [1]


# ---- Step 3: security --------------------------------------------------------------------

def test_unhandled_error_returns_a_plain_500_body(env, monkeypatch):
    _, Session = env
    import routers.documents as docs_router

    def explode(*_a, **_k):
        raise RuntimeError(f"SELECT * FROM documents WHERE key='{KEY_PREFIX}-api03-abcdef' "
                           'Traceback (most recent call last): File "x.py"')

    monkeypatch.setattr(docs_router, "_doc_summary", explode)
    client = TestClient(app, raise_server_exceptions=False)
    upload_golden(TestClient(app, headers={"X-Reviewer": "tester"}), "capital_call_granite")
    r = client.get("/documents")
    assert r.status_code == 500
    assert r.json() == {"detail": "Internal server error"}
    for leaked in (KEY_PREFIX, "SELECT", "Traceback", "RuntimeError", "x.py"):
        assert leaked not in r.text


def test_every_write_endpoint_requires_x_reviewer():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(config.__file__).parent / "scripts"))
    from check_write_endpoints import write_endpoints

    rows = write_endpoints(app)
    assert len(rows) >= 17
    assert [r for r in rows if not r["requires_reviewer"]] == []


def test_write_endpoints_answer_400_without_reviewer(env):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(config.__file__).parent / "scripts"))
    from check_write_endpoints import write_endpoints

    client, _ = env
    with without_reviewer(client):
        for row in write_endpoints(app):
            path = row["path"].format(document_id=1, transaction_id=1, statement_id=1, alert_id=1, session_id=1)
            kwargs = {"files": {"file": ("x.pdf", b"%PDF-1.4", "application/pdf")}} if path == "/documents" else {"json": {}}
            r = client.request(row["method"], path, **kwargs)
            assert r.status_code == 400, (row, r.status_code, r.text)
            assert r.json() == {"detail": "X-Reviewer header is required"}


def _snapshot(Session, doc_id):
    cols_t = [c.key for c in Transaction.__table__.columns]
    cols_s = [c.key for c in Statement.__table__.columns]
    with Session() as db:
        t = [tuple(getattr(r, c) for c in cols_t) for r in db.scalars(
            select(Transaction).where(Transaction.document_id == doc_id).order_by(Transaction.id))]
        s = [tuple(getattr(r, c) for c in cols_s) for r in db.scalars(
            select(Statement).where(Statement.document_id == doc_id).order_by(Statement.id))]
    return t, s


WRITE_BODIES = {
    "/transactions/{transaction_id}": {"amount": "1.00", "effective_date": "2020-01-01", "type": "fee"},
    "/transactions/{transaction_id}/reject": {"reason": "try to change a posted row"},
    "/statements/{statement_id}/reject": {"reason": "try to change a posted row"},
    "/documents/{document_id}/match/override": {"fund_id": 1, "investor_id": 1},
    "/documents/{document_id}/approve-all": {"resolve_alerts": True},
    "/chat/sessions/{session_id}/messages": {"content": "change the posted amount"},
}


def test_no_write_endpoint_changes_posted_rows(env, fake_chat):
    """Every write endpoint from scripts/check_write_endpoints.py, aimed at a document
    whose transactions and statement are posted: the posted rows stay byte for byte."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(config.__file__).parent / "scripts"))
    from check_write_endpoints import write_endpoints
    from fakes_chat import ScriptedChatClient, text

    client, Session = env
    call_doc = upload_golden(client, "capital_call_granite")
    stmt_doc = upload_golden(client, "statement_granite")
    for doc_id in (call_doc, stmt_doc):
        r = client.post(f"/documents/{doc_id}/approve-all", json={"resolve_alerts": True})
        assert r.status_code == 200, r.text
    with Session() as db:
        txn = db.scalars(select(Transaction).where(Transaction.document_id == call_doc,
                                                   Transaction.status == "posted")).first()
        stmt = db.scalars(select(Statement).where(Statement.document_id == stmt_doc,
                                                  Statement.status == "posted")).first()
        assert txn is not None and stmt is not None
        alert_id = db.scalar(select(Alert.id).order_by(Alert.id).limit(1)) or 1
    session_id = client.post("/chat/sessions").json()["id"]
    fake_chat.client = ScriptedChatClient([text("I cannot change posted rows.")] * 4)

    before = {d: _snapshot(Session, d) for d in (call_doc, stmt_doc)}
    tried = []
    for doc_id in (call_doc, stmt_doc):
        for row in write_endpoints(app):
            path = row["path"].format(document_id=doc_id, transaction_id=txn.id, statement_id=stmt.id,
                                      alert_id=alert_id, session_id=session_id)
            if row["path"] == "/documents":
                pdf, _ = GOLDEN_FIXTURES["capital_call_granite"]()
                r = client.post(path, files={"file": ("again.pdf", pdf, "application/pdf")})
            else:
                r = client.request(row["method"], path, json=WRITE_BODIES.get(row["path"], {}))
            assert r.status_code < 500, (row, r.text)
            tried.append(row["path"])
    assert set(tried) == {r["path"] for r in write_endpoints(app)}
    assert {d: _snapshot(Session, d) for d in (call_doc, stmt_doc)} == before


def test_upload_over_the_limit_is_refused_before_the_body_is_read(env):
    client, _ = env
    r = client.post("/documents", content=b"x" * 10, headers={
        "Content-Type": "multipart/form-data; boundary=b",
        "Content-Length": str(config.MAX_UPLOAD_BYTES + 1024 * 1024)})
    assert r.status_code == 413
    assert "25 MB" in r.json()["detail"]


def test_filenames_never_reach_a_filesystem_path(env):
    import storage
    client, Session = env
    pdf, _ = GOLDEN_FIXTURES["capital_call_granite"]()
    name = "../../etc/<script>alert(1)</script>.pdf"
    r = client.post("/documents", files={"file": (name, pdf, "application/pdf")})
    assert r.status_code == 202
    with Session() as db:
        doc = db.get(Document, r.json()["id"])
        assert doc.filename == name  # stored as text, unchanged
        assert doc.storage_path == f"{doc.sha256[:2]}/{doc.sha256}.pdf"
        assert storage.absolute_path(doc.storage_path).is_file()
    assert client.get(f"/documents/{doc.id}").json()["filename"] == name
    f = client.get(f"/documents/{doc.id}/file")
    assert f.status_code == 200 and f.content == pdf
    disposition = f.headers["content-disposition"]
    assert "<script>" not in disposition and "\n" not in disposition and "../" not in disposition


def test_cors_origins_come_from_config_and_are_never_a_wildcard():
    from starlette.middleware.cors import CORSMiddleware
    [cors] = [m for m in app.user_middleware if m.cls is CORSMiddleware]
    assert cors.kwargs["allow_origins"] == config.CORS_ORIGINS
    assert "*" not in config.CORS_ORIGINS
    client = TestClient(app)
    ok = client.options("/health", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    evil = client.options("/health", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in evil.headers
