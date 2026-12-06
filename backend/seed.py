"""Insert placeholder sample data. Safe to run repeatedly (idempotent).

transactions/ held no PDFs at setup time, so these are placeholders.
"""
from sqlalchemy import func, select

from database import SessionLocal, init_db
from money import to_cents
from models import Fund, Holding, Investor

FUNDS = [
    {"name": "Granite Peak Capital Partners III", "aliases": "Granite Peak III,GPCP III", "commitment_currency": "USD"},
    {"name": "Harborview Growth Equity Fund II", "aliases": "Harborview II,HGEF II", "commitment_currency": "USD"},
    {"name": "Northbridge Real Assets Fund IV", "aliases": "Northbridge IV,NRAF IV", "commitment_currency": "USD"},
]

INVESTORS = [
    {"name": "Alder Family Trust", "account_number": "ACC-1001"},
    {"name": "Birchwood Foundation", "account_number": "ACC-1002"},
    {"name": "Cedar Street Holdings LLC", "account_number": "ACC-1003"},
    {"name": "Dana Whitfield IRA", "account_number": "ACC-1004"},
    {"name": "Elm Ridge Endowment", "account_number": None},
    {"name": "Foxglove Partners LP", "account_number": "ACC-1006"},
]

# (investor name, fund name, commitment in dollars; stored as cents)
HOLDINGS = [
    ("Alder Family Trust", "Granite Peak Capital Partners III", "1000000.00"),
    ("Alder Family Trust", "Harborview Growth Equity Fund II", "500000.00"),
    ("Birchwood Foundation", "Granite Peak Capital Partners III", "2500000.00"),
    ("Cedar Street Holdings LLC", "Northbridge Real Assets Fund IV", "750000.00"),
    ("Cedar Street Holdings LLC", "Harborview Growth Equity Fund II", "250000.00"),
    ("Dana Whitfield IRA", "Harborview Growth Equity Fund II", "100000.00"),
    ("Elm Ridge Endowment", "Northbridge Real Assets Fund IV", "5000000.00"),
    ("Elm Ridge Endowment", "Granite Peak Capital Partners III", "3000000.00"),
    ("Foxglove Partners LP", "Northbridge Real Assets Fund IV", "1250000.00"),
]


def seed_session(db) -> dict:
    """Insert the sample funds, investors and holdings into db and commit. Idempotent."""
    funds = {}
    for data in FUNDS:
        fund = db.scalar(select(Fund).where(Fund.name == data["name"]))
        if fund is None:
            fund = Fund(**data)
            db.add(fund)
        funds[data["name"]] = fund

    investors = {}
    for data in INVESTORS:
        inv = db.scalar(select(Investor).where(Investor.name == data["name"]))
        if inv is None:
            inv = Investor(**data)
            db.add(inv)
        investors[data["name"]] = inv

    db.flush()

    for inv_name, fund_name, amount in HOLDINGS:
        inv, fund = investors[inv_name], funds[fund_name]
        exists = db.scalar(
            select(Holding).where(Holding.investor_id == inv.id, Holding.fund_id == fund.id)
        )
        if exists is None:
            db.add(Holding(investor_id=inv.id, fund_id=fund.id, commitment_amount_cents=to_cents(amount)))

    db.commit()
    return {m.__tablename__: db.scalar(select(func.count()).select_from(m)) for m in (Fund, Investor, Holding)}


def seed():
    init_db()
    with SessionLocal() as db:
        return seed_session(db)


if __name__ == "__main__":
    print(seed())
