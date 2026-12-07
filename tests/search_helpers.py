"""Shared setup for the Part 12 search tests: a temp database with the seed
reference data and the four golden fixtures uploaded through the real pipeline
(FakeLLM serves classification and extraction from the goldens, no network)."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import config
from conftest import seed_reference_data
from database import get_db, init_db
from fakes_llm import FakeLLM
from fixtures import GOLDEN_FIXTURES
from main import app
from models import Document, Fund


@pytest.fixture
def search_env(tmp_path, storage_tmp, monkeypatch, fake_llm, fake_extraction):
    monkeypatch.setattr(config, "TODAY_OVERRIDE", date(2026, 12, 6))
    engine = create_engine(f"sqlite:///{tmp_path / 'search.db'}", connect_args={"check_same_thread": False})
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
    client = TestClient(app, headers={"X-Reviewer": "tester"})
    docs = {}
    for name, generator in GOLDEN_FIXTURES.items():
        pdf, _ = generator()
        r = client.post("/documents", files={"file": (f"{name}.pdf", pdf, "application/pdf")})
        assert r.status_code == 202, r.text
        docs[name] = r.json()["id"]
    env = type("SearchEnv", (), {})()
    env.client, env.Session, env.docs, env.fake = client, Session, docs, fake
    with Session() as db:
        env.granite_fund_id = db.scalar(select(Fund.id).where(Fund.name == "Granite Peak Capital Partners III"))
        env.documents = {name: db.get(Document, i) for name, i in docs.items()}
    yield env
    app.dependency_overrides.clear()
