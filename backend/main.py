from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import get_db, init_db
from models import Document, Fund, Holding, Investor
from money import from_cents
from routers import chat, dashboard, documents, review, search


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Fund Transaction Intake", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    # 5173: vite dev server; 5174: vite preview used by the E2E tests (Part 11).
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173",
                   "http://localhost:5174", "http://127.0.0.1:5174"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(documents.router)
app.include_router(review.router)
app.include_router(dashboard.router)
app.include_router(search.router)
app.include_router(chat.router)


@app.get("/health")
def health(db: Session = Depends(get_db)):
    """Part 11: database status and pipeline queue depth (documents whose pipeline
    has not finished and whose status is uploaded or processing)."""
    try:
        db.execute(text("SELECT 1"))
        queue_depth = db.scalar(select(func.count(Document.id)).where(
            Document.pipeline_finished_at.is_(None), Document.status.in_(("uploaded", "processing"))))
    except SQLAlchemyError as e:
        return JSONResponse(status_code=503, content={
            "status": "error", "database": "error", "database_error": type(e).__name__, "queue_depth": None})
    return {"status": "ok", "database": "ok", "queue_depth": queue_depth}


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
        select(Holding, Investor.name, Fund.name, Fund.commitment_currency)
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
            "currency": currency,  # the fund's commitment currency (Part 10 rule)
        }
        for h, inv_name, fund_name, currency in rows
    ]
