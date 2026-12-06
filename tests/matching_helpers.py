"""Shared fixtures for the Part 7 matcher tests: a temp database with helpers."""
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import init_db
from models import Document, Fund, Holding, Investor


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'match.db'}")
    init_db(bind=engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    yield session
    session.close()


def fund(db, name, aliases=None):
    f = Fund(name=name, aliases=aliases)
    db.add(f)
    db.flush()
    return f


def investor(db, name, account=None, holds=()):
    i = Investor(name=name, account_number=account)
    db.add(i)
    db.flush()
    for f in holds:
        db.add(Holding(investor_id=i.id, fund_id=f.id, commitment_amount_cents=100_000_00))
    db.flush()
    return i


def document(db, doc_type="capital_call", n=1):
    d = Document(sha256=f"{n:064d}", filename=f"doc{n}.pdf", doc_type=doc_type, status="processing")
    db.add(d)
    db.flush()
    return d


def extraction(fund_name="Granite Peak Capital Partners III", investor_name="Alder Family Trust",
               account_number=None, round_number=4, notice_date=date(2026, 11, 14)):
    return {"fund_name": fund_name, "investor_name": investor_name, "account_number": account_number,
            "round_number": round_number, "notice_date": notice_date}
