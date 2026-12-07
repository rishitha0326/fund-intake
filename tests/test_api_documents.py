"""API tests: each test gets its own SQLite file and storage directory."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import services
from conftest import seed_reference_data
from database import get_db, init_db
from main import app
from models import Alert, Document


@pytest.fixture
def env(tmp_path, storage_tmp):
    engine = create_engine(f"sqlite:///{tmp_path / 'api.db'}", connect_args={"check_same_thread": False})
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
        yield client, Session, storage_tmp
    app.dependency_overrides.clear()
    engine.dispose()


def upload(client, data, name="notice.pdf"):
    return client.post("/documents", files={"file": (name, data, "application/pdf")})


def count(Session, model, *where):
    with Session() as db:
        return db.scalar(select(func.count()).select_from(model).where(*where))


def files_in(storage):
    return [p for p in storage.rglob("*") if p.is_file()]


def test_upload_valid_pdf_creates_row_and_file(env, make_pdf):
    client, Session, storage = env
    r = upload(client, make_pdf(pages=2))

    assert r.status_code == 202
    body = r.json()
    assert body["status"] == "created"
    assert body["filename"] == "notice.pdf"
    assert body["page_count"] == 2
    assert len(body["sha256"]) == 64
    assert count(Session, Document) == 1
    assert len(files_in(storage)) == 1
    with Session() as db:
        doc = db.get(Document, body["id"])
        # The pipeline ran in the background: classified, extracted, validated
        # clean, matched, drafts created, then left for review (Part 8).
        assert doc.status == "needs_review" and doc.pipeline_step == "finish"
        assert doc.storage_path == f"{body['sha256'][:2]}/{body['sha256']}.pdf"


def test_duplicate_upload_returns_409_and_one_alert(env, make_pdf):
    client, Session, storage = env
    data = make_pdf()
    first = upload(client, data, "original.pdf").json()

    r = upload(client, data, "copy.pdf")

    assert r.status_code == 409
    body = r.json()
    assert body["status"] == "duplicate"
    assert body["existing_document_id"] == first["id"]
    assert count(Session, Document) == 1
    assert len(files_in(storage)) == 1
    assert count(Session, Alert, Alert.type == "duplicate_document") == 1
    with Session() as db:
        alert = db.get(Alert, body["alert_id"])
    assert alert.severity == "warning"
    assert alert.document_id == first["id"]
    assert alert.message.startswith(f"copy.pdf is an exact duplicate of document {first['id']} (original.pdf), uploaded ")
    assert alert.message.endswith("It was not imported.")


def test_non_pdf_returns_422_and_no_row(env):
    client, Session, storage = env
    r = upload(client, b"hello, not a pdf", "notes.txt")

    assert r.status_code == 422
    assert "not a PDF" in r.json()["detail"]
    assert count(Session, Document) == 0
    assert files_in(storage) == []


def test_get_file_returns_uploaded_bytes(env, make_pdf):
    client, _, _ = env
    data = make_pdf(marker="bytes")
    doc_id = upload(client, data).json()["id"]

    r = client.get(f"/documents/{doc_id}/file")

    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content == data


def test_list_and_get_documents(env, make_pdf):
    client, _, _ = env
    a = upload(client, make_pdf(marker="a"), "a.pdf").json()["id"]
    b = upload(client, make_pdf(marker="b"), "b.pdf").json()["id"]

    listed = client.get("/documents").json()
    assert [d["id"] for d in listed] == [b, a]  # newest first
    assert set(listed[0]) == {"id", "filename", "status", "doc_type", "created_at"}
    assert client.get(f"/documents/{a}").json()["filename"] == "a.pdf"
    assert client.get("/documents/9999").status_code == 404


def test_resolve_alert_removes_it_from_list(env, make_pdf):
    client, Session, _ = env
    data = make_pdf()
    upload(client, data)
    alert_id = upload(client, data).json()["alert_id"]
    assert [a["id"] for a in client.get("/alerts").json()] == [alert_id]

    r = client.post(f"/alerts/{alert_id}/resolve", headers={"X-Reviewer": "Alice"})

    assert r.status_code == 200
    assert r.json()["resolved_at"] is not None
    assert r.json()["resolved_by"] == "Alice"
    with Session() as db:
        assert db.get(Alert, alert_id).resolved_at is not None
    assert client.get("/alerts").json() == []
    assert client.post("/alerts/9999/resolve", headers={"X-Reviewer": "Alice"}).status_code == 404


def test_race_on_same_hash_leaves_one_row(env, make_pdf, monkeypatch):
    """Simulate two simultaneous uploads: the lookup misses, then the other upload's
    row lands (a direct DB write) before our insert. The unique constraint must win."""
    client, Session, _ = env
    data = make_pdf(marker="race")
    sha = services.storage.sha256_hex(data)

    real_find = services.find_document_by_sha
    calls = {"n": 0}

    def racy_find(db, sha_):
        calls["n"] += 1
        if calls["n"] == 1:
            with Session() as other:  # the "other" upload commits first
                other.add(Document(sha256=sha_, filename="other.pdf", status="uploaded",
                                   storage_path=services.storage.relative_path_for(sha_), page_count=1))
                other.commit()
            return None  # our lookup ran before that commit
        return real_find(db, sha_)

    monkeypatch.setattr(services, "find_document_by_sha", racy_find)
    r = upload(client, data, "mine.pdf")

    assert r.status_code == 409
    assert count(Session, Document) == 1
    assert count(Session, Document, Document.sha256 == sha) == 1
    assert count(Session, Alert, Alert.type == "duplicate_document") == 1
