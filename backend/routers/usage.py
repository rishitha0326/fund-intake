"""Usage and cost reporting (Part 15). Token counts and latency only, never content.

GET /usage/pipeline?since=YYYY-MM-DD  pipeline model calls by step (classify, extract, extract_repair)
GET /usage/summary?since=YYYY-MM-DD   pipeline and chat totals side by side

GET /chat/usage (Part 13) is unchanged. Costs are estimates from
config.MODEL_PRICES_USD_PER_MTOK (checked on config.MODEL_PRICES_CHECKED_ON).
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database import get_db
from routers.chat import chat_usage_totals, parse_since
from usage import pipeline_totals, prices_payload

router = APIRouter(prefix="/usage", tags=["usage"])


@router.get("/pipeline")
def pipeline_usage(since: str | None = None, db: Session = Depends(get_db)):
    return pipeline_totals(db, parse_since(since))


@router.get("/summary")
def usage_summary(since: str | None = None, db: Session = Depends(get_db)):
    start = parse_since(since)
    pipeline = pipeline_totals(db, start)
    chat = chat_usage_totals(db, start)
    pipeline.pop("prices")
    chat.pop("prices")
    return {
        "since": start.isoformat() if start else None,
        "pipeline": pipeline,
        "chat": chat,
        "prices": prices_payload(),
    }
