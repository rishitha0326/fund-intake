"""Chat endpoints (Part 13).

POST /chat/sessions                     create (X-Reviewer)
POST /chat/sessions/{id}/messages       ask (X-Reviewer); JSON, or Server-Sent Events when the
                                        request sends Accept: text/event-stream (or ?stream=true)
GET  /chat/sessions/{id}/messages       history
GET  /chat/usage?since=YYYY-MM-DD       totals, no message content

SSE events: `tool` ({"name"}) while tools run, then `token` ({"text"}) chunks of the
final answer, then `done` (message id, citations, grounding status). Tokens are sent
after the grounding check, so a reader never sees a figure that is then corrected.
"""
from __future__ import annotations

import json
import queue
import re
import statistics
import threading
from datetime import date, datetime, time as dtime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

import config
from agent import client as chat_client
from agent.loop import TurnResult, run_turn
from database import get_db
from models import ChatMessage, ChatSession
from routers.review import Reviewer

router = APIRouter(prefix="/chat")


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(..., min_length=1, max_length=config.CHAT_MAX_MESSAGE_CHARS)


def _today() -> date:
    return config.TODAY_OVERRIDE or date.today()


def _loads(text: str | None):
    return json.loads(text) if text else None


def _message(m: ChatMessage) -> dict:
    grounding = _loads(m.grounding_json)
    return {
        "id": m.id, "session_id": m.session_id, "role": m.role, "content": m.content,
        "citations": _loads(m.citations_json) or [],
        "grounding": grounding,
        "tool_calls": _loads(m.tool_calls_json),
        "model": m.model, "input_tokens": m.input_tokens, "output_tokens": m.output_tokens,
        "latency_ms": m.latency_ms, "tool_call_count": m.tool_call_count,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def _session_or_404(db: Session, session_id: int) -> ChatSession:
    s = db.get(ChatSession, session_id)
    if s is None:
        raise HTTPException(404, f"Chat session {session_id} not found")
    return s


@router.post("/sessions", status_code=201)
def create_session(reviewer: Reviewer, db: Session = Depends(get_db)):
    s = ChatSession(created_by=reviewer)
    db.add(s)
    db.commit()
    return {"id": s.id, "created_by": s.created_by, "created_at": s.created_at.isoformat()}


@router.get("/sessions/{session_id}/messages")
def list_messages(session_id: int, db: Session = Depends(get_db)):
    _session_or_404(db, session_id)
    rows = db.scalars(select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.id))
    return [_message(m) for m in rows]


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _chunks(text: str) -> list[str]:
    """The answer in small pieces (a few words each); joined they equal the text."""
    parts = re.findall(r"\S+\s*|\s+", text)
    return ["".join(parts[i:i + 4]) for i in range(0, len(parts), 4)]


def _done_payload(result: TurnResult) -> dict:
    g = result.grounding
    return {"message_id": result.message_id, "citations": result.citations, "status": result.status,
            "grounding": {"passed": bool(g.get("passed")), "repaired": bool(g.get("repaired")),
                          "unverified": bool(g.get("unverified")), "status": g.get("status")}}


@router.post("/sessions/{session_id}/messages")
def post_message(session_id: int, body: MessageIn, reviewer: Reviewer, request: Request,
                 stream: bool = False, db: Session = Depends(get_db)):
    _session_or_404(db, session_id)
    turns = db.scalar(select(func.count(ChatMessage.id)).where(
        ChatMessage.session_id == session_id, ChatMessage.role == "user"))
    if turns >= config.CHAT_MAX_TURNS_PER_SESSION:
        raise HTTPException(409, f"This session has reached {config.CHAT_MAX_TURNS_PER_SESSION} questions. "
                                 "Start a new session.")
    content = body.content.strip()
    if not content:
        raise HTTPException(422, "Message content is empty")
    today = _today()
    wants_sse = stream or "text/event-stream" in request.headers.get("accept", "")

    if not wants_sse:
        try:
            client = chat_client.get_chat_client()
        except Exception:
            client = _BrokenClient()
        result = run_turn(session_id, content, db, client, today)
        return _message(db.get(ChatMessage, result.message_id))

    factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
    events: queue.Queue = queue.Queue()

    def worker():
        with factory() as wdb:
            try:
                try:
                    client = chat_client.get_chat_client()
                except Exception:
                    client = _BrokenClient()
                result = run_turn(session_id, content, wdb, client, today,
                                  on_event=lambda kind, data: events.put((kind, data)))
                events.put(("_result", result))
            except Exception as e:  # never leak details; the turn is logged by run_turn
                events.put(("_error", type(e).__name__))

    def generate():
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        while True:
            kind, data = events.get()
            if kind == "tool":
                yield _sse("tool", {"name": data["name"]})
            elif kind == "_result":
                for piece in _chunks(data.content):
                    yield _sse("token", {"text": piece})
                yield _sse("done", _done_payload(data))
                break
            elif kind == "_error":
                yield _sse("error", {"detail": "The assistant could not answer right now. Please try again."})
                break
        thread.join(timeout=1)

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class _BrokenClient:
    """Stands in when no client can be built (for example a missing API key):
    every call fails, so run_turn returns the user-facing error after one retry."""

    def create_message(self, **_):
        raise RuntimeError("chat client unavailable")


def _cost(rows) -> tuple[Decimal | None, list[str]]:
    total, unpriced = Decimal("0"), set()
    for model, inp, out, cw, cr in rows:
        prices = config.CHAT_PRICES_USD_PER_MTOK.get(model or "")
        if prices is None:
            unpriced.add(model or "unknown")
            continue
        total += (Decimal(inp or 0) * Decimal(prices["input"]) + Decimal(out or 0) * Decimal(prices["output"])
                  + Decimal(cw or 0) * Decimal(prices["cache_write_5m"])
                  + Decimal(cr or 0) * Decimal(prices["cache_read"])) / Decimal(1_000_000)
    return total, sorted(unpriced)


def parse_since(since: str | None) -> date | None:
    if not since:
        return None
    try:
        return date.fromisoformat(since)
    except ValueError:
        raise HTTPException(422, f"since must be an ISO date (YYYY-MM-DD), got {since!r}")


@router.get("/usage")
def usage(since: str | None = None, db: Session = Depends(get_db)):
    """Totals over assistant messages created on or after `since` (UTC date). No content."""
    return chat_usage_totals(db, parse_since(since))


def chat_usage_totals(db: Session, start: date | None) -> dict:
    since = start.isoformat() if start else None
    q = select(ChatMessage.model, ChatMessage.input_tokens, ChatMessage.output_tokens,
               ChatMessage.cache_creation_input_tokens, ChatMessage.cache_read_input_tokens,
               ChatMessage.latency_ms, ChatMessage.tool_call_count, ChatMessage.grounding_json
               ).where(ChatMessage.role == "assistant")
    if start:
        q = q.where(ChatMessage.created_at >= datetime.combine(start, dtime.min))
    rows = db.execute(q).all()
    cost, unpriced = _cost([(r[0], r[1], r[2], r[3], r[4]) for r in rows])
    latencies = [r.latency_ms for r in rows if r.latency_ms is not None]
    statuses = [(_loads(r.grounding_json) or {}).get("status") for r in rows]
    return {
        "since": since,
        "turns": len(rows),
        "input_tokens": sum(r[1] or 0 for r in rows),
        "output_tokens": sum(r[2] or 0 for r in rows),
        "cache_creation_input_tokens": sum(r[3] or 0 for r in rows),
        "cache_read_input_tokens": sum(r[4] or 0 for r in rows),
        "tool_calls": sum(r.tool_call_count or 0 for r in rows),
        "estimated_cost_usd": f"{cost:.6f}",
        "estimated_cost_usd_per_turn": f"{cost / len(rows):.6f}" if rows else None,  # Part 15
        "unpriced_models": unpriced,
        "median_latency_ms": int(statistics.median(latencies)) if latencies else None,
        "repaired_answers": statuses.count("repaired") + statuses.count("unverified"),
        "unverified_answers": statuses.count("unverified"),
        "model_errors": statuses.count("model_error"),
        "prices": {"usd_per_million_tokens": config.CHAT_PRICES_USD_PER_MTOK,
                   "checked_on": config.CHAT_PRICES_CHECKED_ON, "source": config.CHAT_PRICES_SOURCE},
    }
