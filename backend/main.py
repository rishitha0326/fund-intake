from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import get_db, init_db
from models import Fund, Holding, Investor
from money import from_cents
from routers import dashboard, documents, review


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Fund Transaction Intake", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(documents.router)
app.include_router(review.router)
app.include_router(dashboard.router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/funds")
def list_funds(db: Session = Depends(get_db)):
    return [
        {"id": f.id, "name": f.name, "aliases": f.aliases, "commitment_currency": f.commitment_currency}
        for f in db.scalars(select(Fund).order_by(Fund.id))
    ]


@app.get("/investors")
def list_investors(db: Session = Depends(get_db)):
    return [
        {"id": i.id, "name": i.name, "account_number": i.account_number}
        for i in db.scalars(select(Investor).order_by(Investor.id))
    ]


@app.get("/holdings")
def list_holdings(db: Session = Depends(get_db)):
    rows = db.execute(
        select(Holding, Investor.name, Fund.name)
        .join(Investor, Holding.investor_id == Investor.id)
        .join(Fund, Holding.fund_id == Fund.id)
        .order_by(Holding.id)
    )
    return [
        {
            "id": h.id,
            "investor_id": h.investor_id,
            "investor_name": inv_name,
            "fund_id": h.fund_id,
            "fund_name": fund_name,
            "commitment_amount": str(from_cents(h.commitment_cents)),
        }
        for h, inv_name, fund_name in rows
    ]
