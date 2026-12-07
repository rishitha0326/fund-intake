import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import config
from database import SessionLocal, get_db, init_db
from models import Document, Fund, Holding, Investor
from money import from_cents
from recovery import mark_interrupted
from routers import chat, dashboard, documents, review, search, usage

log = logging.getLogger("main")


def recover_interrupted() -> list[int]:
    """Part 15: documents left mid-pipeline by a restart go to needs_review with an alert."""
    with SessionLocal() as db:
        ids = mark_interrupted(db)
    if ids:
        log.warning("marked %d interrupted document(s) needs_review: %s", len(ids), ids)
    return ids


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    recover_interrupted()
    yield


app = FastAPI(title="Fund Transaction Intake", lifespan=lifespan)


app.include_router(documents.router)
app.include_router(review.router)
app.include_router(dashboard.router)
app.include_router(search.router)
app.include_router(chat.router)
app.include_router(usage.router)


# Multipart framing around the PDF (boundaries, part headers) is far below this.
UPLOAD_OVERHEAD_BYTES = 64 * 1024


@app.middleware("http")
async def reject_oversize_uploads(request: Request, call_next):
    """Part 15: refuse an upload whose declared Content-Length is over the limit
    before the body is read. Without a Content-Length (chunked), Starlette spools
    the multipart body to a temporary file (memory only up to 1 MB) and the
    handler reads at most MAX_UPLOAD_BYTES + 1 bytes of it."""
    if request.method == "POST" and request.url.path == "/documents":
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > config.MAX_UPLOAD_BYTES + UPLOAD_OVERHEAD_BYTES:
            return JSONResponse(status_code=413, content={
                "detail": f"File is larger than the {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit"})
    return await call_next(request)


# Added last, so it is the outermost middleware and the 413 above carries CORS headers.
app.add_middleware(
    CORSMiddleware,
    # From config.CORS_ORIGINS (env CORS_ORIGINS); never "*" (Part 15).
    allow_origins=config.CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    """Part 15: an unexpected error returns a fixed body. No stack trace, SQL, message
    text or key reaches the client; the log gets the exception type only."""
    log.error("unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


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
