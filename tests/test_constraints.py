"""Schema constraints, enforced by the database. Each test gets its own SQLite file."""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import init_db
from models import Document, Fund, Holding, Investor, Statement, Transaction
from money import from_cents, to_cents


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'constraints.db'}")
    init_db(bind=engine)  # alembic upgrade head
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def holding(db):
    inv = Investor(name="Test Investor")
    fund = Fund(name="Test Fund")
    db.add_all([inv, fund])
    db.flush()
    h = Holding(investor_id=inv.id, fund_id=fund.id, commitment_amount_cents=100_000_00)
    db.add(h)
    db.commit()
    return h


def doc(sha="a" * 64, **kw):
    return Document(sha256=sha, filename="notice.pdf", **kw)


def test_foreign_keys_pragma_is_on(db):
    assert db.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_duplicate_sha256_rejected(db):
    db.add(doc())
    db.commit()
    db.add(doc())
    with pytest.raises(IntegrityError):
        db.commit()


def test_bad_doc_type_rejected(db):
    db.add(doc(doc_type="bank_statement"))
    with pytest.raises(IntegrityError):
        db.commit()


def test_null_doc_type_allowed(db):
    db.add(doc(doc_type=None))
    db.commit()


def test_bad_document_status_rejected(db):
    db.add(doc(status="archived"))
    with pytest.raises(IntegrityError):
        db.commit()


def test_bad_transaction_type_rejected(db):
    d = doc()
    db.add(d)
    db.flush()
    db.add(Transaction(document_id=d.id, type="interest", amount_cents=100, effective_date=date(2026, 1, 1)))
    with pytest.raises(IntegrityError):
        db.commit()


def test_confidence_out_of_range_rejected(db):
    d = doc()
    db.add(d)
    db.flush()
    db.add(Transaction(document_id=d.id, type="fee", amount_cents=100,
                       effective_date=date(2026, 1, 1), confidence=1.5))
    with pytest.raises(IntegrityError):
        db.commit()


def test_holding_with_bad_investor_rejected(db):
    fund = Fund(name="Lonely Fund")
    db.add(fund)
    db.flush()
    db.add(Holding(investor_id=9999, fund_id=fund.id, commitment_amount_cents=1))
    with pytest.raises(IntegrityError):
        db.commit()


def test_duplicate_holding_rejected(db, holding):
    db.add(Holding(investor_id=holding.investor_id, fund_id=holding.fund_id, commitment_amount_cents=1))
    with pytest.raises(IntegrityError):
        db.commit()


def test_duplicate_statement_rejected(db, holding):
    d = doc()
    db.add(d)
    db.flush()
    as_of = date(2026, 9, 30)
    db.add(Statement(holding_id=holding.id, document_id=d.id, as_of_date=as_of, ending_capital_cents=1))
    db.commit()
    db.add(Statement(holding_id=holding.id, document_id=d.id, as_of_date=as_of, ending_capital_cents=2))
    with pytest.raises(IntegrityError):
        db.commit()


def test_timestamps_default_on_insert(db):
    d = doc()
    db.add(d)
    db.commit()
    db.refresh(d)
    assert d.created_at is not None and d.updated_at is not None


# --- money helpers ---------------------------------------------------------

def test_money_round_trip():
    assert to_cents("1234.56") == 123456
    assert from_cents(123456) == Decimal("1234.56")


def test_money_rejects_sub_cent():
    with pytest.raises(ValueError):
        to_cents("1.005")


@pytest.mark.parametrize("value, cents", [
    ("0", 0), ("1", 100), ("1.5", 150), ("-20.10", -2010),
    (Decimal("99.99"), 9999), ("1000000.00", 100000000),
])
def test_to_cents_values(value, cents):
    assert to_cents(value) == cents


@pytest.mark.parametrize("bad", ["abc", "", "NaN", "Infinity"])
def test_to_cents_rejects_junk(bad):
    with pytest.raises(ValueError):
        to_cents(bad)


def test_to_cents_rejects_float():
    with pytest.raises(TypeError):
        to_cents(1.1)


@pytest.mark.parametrize("value", [-0.01, 1.01])
def test_classification_confidence_out_of_range_rejected(db, value):
    db.add(doc(classification_confidence=value))
    with pytest.raises(IntegrityError):
        db.commit()


@pytest.mark.parametrize("value", [None, 0.0, 0.8, 1.0])
def test_classification_confidence_in_range_allowed(db, value):
    db.add(doc(classification_confidence=value))
    db.commit()
