"""Part 11 API additions: alert filters, resolve with X-Reviewer, /health."""
from datetime import datetime, timezone

from conftest import without_reviewer
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import get_db, init_db
from main import app
from models import Alert, Document

ALICE = {"X-Reviewer": "Alice"}


@pytest.fixture
def env(tmp_path, storage_tmp):
    engine = create_engine(f"sqlite:///{tmp_path / 'alerts.db'}", connect_args={"check_same_thread": False})
    init_db(bind=engine)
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


def add_doc(Session, n, status="needs_review", finished=True):
    with Session() as db:
        doc = Document(sha256=f"{n:064d}", filename=f"doc{n}.pdf", status=status,
                       pipeline_finished_at=datetime.now(timezone.utc) if finished else None)
        db.add(doc)
        db.commit()
        return doc.id


def add_alert(Session, type_, severity, document_id=None, resolved=False):
    with Session() as db:
        a = Alert(type=type_, severity=severity, document_id=document_id, message=f"{type_} message",
                  resolved_at=datetime.now(timezone.utc) if resolved else None)
        db.add(a)
        db.commit()
        return a.id


@pytest.fixture
def alerts(env):
    _, Session = env
    d1, d2 = add_doc(Session, 1), add_doc(Session, 2)
    return {
        "fund": add_alert(Session, "fund_unmatched", "warning", d1),
        "conflict": add_alert(Session, "identity_conflict", "error", d1),
        "other_doc": add_alert(Session, "fund_unmatched", "warning", d2),
        "resolved": add_alert(Session, "investor_unmatched", "warning", d2, resolved=True),
        "d1": d1, "d2": d2,
    }


def ids(r):
    assert r.status_code == 200, r.text
    return {a["id"] for a in r.json()}


def test_alerts_default_unresolved_only(env, alerts):
    client, _ = env
    assert ids(client.get("/alerts")) == {alerts["fund"], alerts["conflict"], alerts["other_doc"]}


def test_alerts_filters(env, alerts):
    client, _ = env
    assert ids(client.get("/alerts?severity=error")) == {alerts["conflict"]}
    assert ids(client.get("/alerts?type=fund_unmatched")) == {alerts["fund"], alerts["other_doc"]}
    assert ids(client.get(f"/alerts?document_id={alerts['d1']}")) == {alerts["fund"], alerts["conflict"]}
    assert ids(client.get(f"/alerts?type=fund_unmatched&document_id={alerts['d2']}")) == {alerts["other_doc"]}
    assert ids(client.get(f"/alerts?document_id={alerts['d2']}&include_resolved=true")) == {
        alerts["other_doc"], alerts["resolved"]}


def test_alerts_bad_severity_is_422(env, alerts):
    client, _ = env
    assert client.get("/alerts?severity=fatal").status_code == 422


def test_resolve_requires_reviewer(env, alerts):
    client, Session = env
    with without_reviewer(client):
        for headers in ({}, {"X-Reviewer": "   "}):
            r = client.post(f"/alerts/{alerts['fund']}/resolve", headers=headers)
            assert r.status_code == 400
            assert r.json() == {"detail": "X-Reviewer header is required"}
    with Session() as db:
        assert db.get(Alert, alerts["fund"]).resolved_at is None


def test_resolve_stores_reviewer_and_moves_to_resolved(env, alerts):
    client, Session = env
    r = client.post(f"/alerts/{alerts['fund']}/resolve", headers={"X-Reviewer": "  Alice  "})
    assert r.status_code == 200
    assert r.json()["resolved_by"] == "Alice" and r.json()["resolved_at"] is not None
    assert alerts["fund"] not in ids(client.get("/alerts"))
    assert alerts["fund"] in ids(client.get("/alerts?include_resolved=true"))
    # A second resolve by someone else keeps the first reviewer.
    again = client.post(f"/alerts/{alerts['fund']}/resolve", headers={"X-Reviewer": "Bob"})
    assert again.status_code == 200 and again.json()["resolved_by"] == "Alice"


def test_resolve_missing_alert_is_404(env):
    client, _ = env
    assert client.post("/alerts/9999/resolve", headers=ALICE).status_code == 404


def test_health_reports_database_and_queue_depth(env):
    client, Session = env
    add_doc(Session, 1, status="uploaded", finished=False)      # queued
    add_doc(Session, 2, status="processing", finished=False)    # running
    add_doc(Session, 3, status="needs_review", finished=False)  # stopped, not queued
    add_doc(Session, 4, status="uploaded", finished=True)       # finished
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok", "queue_depth": 2}
