"""Builders for Part 10 tests: rows are inserted directly, with amounts in cents
written as literals by the tests themselves."""
import itertools
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import get_db, init_db
from main import app
from models import Document, Fund, Holding, Investor, Statement, Transaction

_seq = itertools.count(1)


class Ledger:
    def __init__(self, session):
        self.db = session

    def fund(self, name="Test Fund I", currency="USD") -> Fund:
        f = Fund(name=name, commitment_currency=currency)
        self.db.add(f)
        self.db.flush()
        return f

    def investor(self, name="Test Investor") -> Investor:
        i = Investor(name=name)
        self.db.add(i)
        self.db.flush()
        return i

    def holding(self, fund: Fund, investor: Investor, commitment_cents: int) -> Holding:
        h = Holding(fund_id=fund.id, investor_id=investor.id, commitment_cents=commitment_cents)
        self.db.add(h)
        self.db.flush()
        return h

    def document(self, holding: Holding | None = None, doc_type="capital_call") -> Document:
        n = next(_seq)
        d = Document(sha256=f"{n:064x}", filename=f"doc{n}.pdf", doc_type=doc_type, status="completed",
                     holding_id=holding.id if holding else None, fund_id=holding.fund_id if holding else None)
        self.db.add(d)
        self.db.flush()
        return d

    def txn(self, holding: Holding, type_: str, cents: int, on: date, status="posted",
            document: Document | None = None, page: int | None = 1) -> Transaction:
        doc = document or self.document(holding)
        t = Transaction(document_id=doc.id, holding_id=holding.id, type=type_, amount_cents=cents,
                        effective_date=on, status=status, source_page=page,
                        posted_by="Tester" if status == "posted" else None)
        self.db.add(t)
        self.db.flush()
        return t

    def statement(self, holding: Holding, on: date, ending_cents: int, contributions_cents: int | None = None,
                  distributions_cents: int | None = None, status="posted") -> Statement:
        doc = self.document(holding, "capital_account_statement")
        s = Statement(holding_id=holding.id, document_id=doc.id, as_of_date=on, ending_capital_cents=ending_cents,
                      contributions_to_date_cents=contributions_cents,
                      distributions_to_date_cents=distributions_cents, status=status)
        self.db.add(s)
        self.db.flush()
        return s

    def commit(self):
        self.db.commit()


def scenario_a(ledger: Ledger) -> Holding:
    """Commitment 1,000,000.00. Posted: calls 250,000.00 (2026-01-15) and
    150,000.00 (2026-03-15), a 5,000.00 fee on the first call (2026-01-15), a
    100,000.00 gross distribution (2026-02-20) with 20,000.00 return of capital
    inside it. Not counted: a draft call of 200,000.00 and a rejected call of
    50,000.00 (both January)."""
    fund = ledger.fund("Scenario A Fund")
    inv = ledger.investor("Scenario A Investor")
    h = ledger.holding(fund, inv, 100_000_000)
    first_call = ledger.document(h)
    ledger.txn(h, "capital_call", 25_000_000, date(2026, 1, 15), document=first_call)
    ledger.txn(h, "fee", 500_000, date(2026, 1, 15), document=first_call, page=2)
    ledger.txn(h, "capital_call", 15_000_000, date(2026, 3, 15))
    dist = ledger.document(h, "distribution")
    ledger.txn(h, "distribution", 10_000_000, date(2026, 2, 20), document=dist)
    ledger.txn(h, "return_of_capital", 2_000_000, date(2026, 2, 20), document=dist)
    ledger.txn(h, "capital_call", 20_000_000, date(2026, 1, 10), status="draft")
    ledger.txn(h, "capital_call", 5_000_000, date(2026, 1, 20), status="rejected")
    ledger.commit()
    return h


@pytest.fixture
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'metrics.db'}", connect_args={"check_same_thread": False})
    init_db(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def ledger(session_factory):
    with session_factory() as db:
        yield Ledger(db)


@pytest.fixture
def client(session_factory):
    def _db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _db
    yield TestClient(app, headers={"X-Reviewer": "tester"})
    app.dependency_overrides.clear()
