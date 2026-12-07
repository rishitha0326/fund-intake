"""API tests for page extraction. Each test gets its own SQLite file and storage dir."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import services
from conftest import seed_reference_data
from database import get_db, init_db
from fixtures import make_capital_call_like_pdf, make_image_only_pdf, make_text_pdf
from main import app
from models import Document, DocumentPage

THREE_PAGES = ["Page one has plenty of text.", "Page two has plenty of text.", "Page three has plenty of text."]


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


def test_upload_text_pdf_creates_page_rows(env):
    client, Session, _ = env
    r = upload(client, make_text_pdf(THREE_PAGES))
    assert r.status_code == 202
    doc_id = r.json()["id"]
    assert count(Session, DocumentPage, DocumentPage.document_id == doc_id) == 3
    detail = client.get(f"/documents/{doc_id}").json()
    assert detail["total_pages"] == 3 and detail["has_text_pages"] == 3


def test_upload_image_only_pdf_flags_pages(env):
    client, Session, _ = env
    doc_id = upload(client, make_image_only_pdf(2)).json()["id"]
    with Session() as db:
        pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == doc_id)).all()
    assert len(pages) == 2 and not any(p.has_text for p in pages)
    detail = client.get(f"/documents/{doc_id}").json()
    assert detail["has_text_pages"] == 0 and detail["total_pages"] == 2
    assert detail["status"] == "needs_review" and detail["pipeline_step"] == "finish"


def test_pages_endpoint_hides_text_unless_asked(env):
    client, _, _ = env
    doc_id = upload(client, make_text_pdf(THREE_PAGES)).json()["id"]

    meta = client.get(f"/documents/{doc_id}/pages").json()
    assert [p["page_number"] for p in meta] == [1, 2, 3]
    assert all(set(p) == {"page_number", "char_count", "has_text"} for p in meta)

    full = client.get(f"/documents/{doc_id}/pages", params={"include_text": "true"}).json()
    assert "Page two" in full[1]["text"]

    one = client.get(f"/documents/{doc_id}/pages/3").json()
    assert one["page_number"] == 3 and "Page three" in one["text"]


def test_missing_page_returns_404(env):
    client, _, _ = env
    doc_id = upload(client, make_text_pdf(THREE_PAGES)).json()["id"]
    assert client.get(f"/documents/{doc_id}/pages/99").status_code == 404
    assert client.get("/documents/9999/pages").status_code == 404


def test_duplicate_upload_adds_no_pages(env):
    client, Session, _ = env
    data = make_capital_call_like_pdf()
    first = upload(client, data)
    assert first.status_code == 202
    assert count(Session, DocumentPage) == 2
    second = upload(client, data, name="again.pdf")
    assert second.status_code == 409
    assert count(Session, DocumentPage) == 2


def test_extraction_failure_rolls_back_everything(env, monkeypatch):
    client, Session, storage = env

    def boom(_path):
        raise RuntimeError("pdf parser exploded")

    monkeypatch.setattr(services, "extract_pages", boom)
    r = upload(client, make_text_pdf(THREE_PAGES))
    assert r.status_code == 422
    assert r.json() == {"detail": "Could not read this PDF"}
    assert count(Session, Document) == 0
    assert count(Session, DocumentPage) == 0
    assert [p for p in storage.rglob("*") if p.is_file()] == []
