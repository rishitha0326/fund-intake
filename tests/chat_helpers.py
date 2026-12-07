"""Shared fake data for the Part 13 chat tests: a temp database with rows
inserted directly (amounts written as literals by the tests)."""
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import init_db
from models import Document, DocumentPage, Fund, Holding, Investor, Transaction

TODAY = date(2026, 12, 9)  # a Wednesday


class ChatData:
    def __init__(self, Session):
        self.Session = Session
        with Session() as db:
            self.fund = self._add(db, Fund(name="Test Fund I", aliases="TF1", commitment_currency="USD"))
            self.other_fund = self._add(db, Fund(name="Other Fund II", commitment_currency="USD"))
            self.alex = self._add(db, Investor(name="Alex Moore"))
            self.pat = self._add(db, Investor(name="Pat Kim"))
            self.pat_jr = self._add(db, Investor(name="Pat Kim Jr."))
            self.h_alex = self._add(db, Holding(investor_id=self.alex.id, fund_id=self.fund.id,
                                                commitment_cents=100_000_000))
            self.h_pat = self._add(db, Holding(investor_id=self.pat.id, fund_id=self.fund.id,
                                               commitment_cents=50_000_000))
            self.h_pat_jr = self._add(db, Holding(investor_id=self.pat_jr.id, fund_id=self.fund.id,
                                                  commitment_cents=50_000_000))
            self.doc = self._add(db, Document(sha256="a" * 64, filename="call.pdf", doc_type="capital_call",
                                              status="completed", holding_id=self.h_alex.id, fund_id=self.fund.id))
            db.add_all([
                DocumentPage(document_id=self.doc.id, page_number=1, text="Capital call $25,000.00",
                             char_count=23, has_text=True),
                DocumentPage(document_id=self.doc.id, page_number=2, text="x" * 5000, char_count=5000,
                             has_text=True),
            ])
            self.posted = self._add(db, Transaction(
                document_id=self.doc.id, holding_id=self.h_alex.id, type="capital_call", amount_cents=2_500_000,
                effective_date=date(2026, 12, 1), status="posted", source_page=1,
                source_quote="Capital call $25,000.00", posted_by="Tester"))
            self.draft = self._add(db, Transaction(
                document_id=self.doc.id, holding_id=self.h_alex.id, type="fee", amount_cents=150_000,
                effective_date=date(2026, 12, 1), status="draft", source_page=1, source_quote="Fee $1,500.00"))
            db.commit()

    @staticmethod
    def _add(db, row):
        db.add(row)
        db.flush()
        return row

    def add_posted_rows(self, n: int, cents: int = 100):
        with self.Session() as db:
            db.add_all(Transaction(document_id=self.doc.id, holding_id=self.h_pat.id, type="capital_call",
                                   amount_cents=cents, effective_date=date(2026, 1, 1 + i % 28), status="posted",
                                   source_page=1, posted_by="Tester") for i in range(n))
            db.commit()


@pytest.fixture
def chat_env(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'chat.db'}", connect_args={"check_same_thread": False})
    init_db(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    data = ChatData(Session)
    yield data
    engine.dispose()
