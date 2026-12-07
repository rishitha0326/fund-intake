"""Model usage logging for the pipeline (Part 15).

UsageRecorder wraps a client (real, cassette or fake) and records one entry per
Messages API call: step, model, token counts, latency and whether it came from a
cassette. It never records request or response content. services.py appends the
entries to documents.model_usage_json in the same transaction as the step's result.

Steps: classify, extract (first extraction call), extract_repair (the retry with
the validation error appended).

pipeline_totals() aggregates the entries for GET /usage/pipeline. Cost is an
estimate from config.MODEL_PRICES_USD_PER_MTOK. Replayed calls carry the token
counts of the original recording but cost nothing to run; they are counted and
priced separately so a replayed test run is never reported as spend.
"""
from __future__ import annotations

import json
import statistics
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

import config

PIPELINE_STEPS = ("classify", "extract", "extract_repair")


def _attr(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _int_or_none(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class UsageRecorder:
    """Wraps a client's create_message. step_for(i) names the i-th call (0-based)."""

    def __init__(self, client, step_for: Callable[[int], str], clock: Callable[[], float] = time.monotonic):
        self.client = client
        self.step_for = step_for
        self.clock = clock
        self.entries: list[dict] = []
        self.replayed = getattr(client, "mode", None) == "replay"  # llm_cassette.CassetteClient

    def create_message(self, **params: Any):
        step = self.step_for(len(self.entries))
        start = self.clock()
        try:
            response = self.client.create_message(**params)
        except Exception as e:
            self._add(step, params.get("model"), None, start, error=type(e).__name__)
            raise
        self._add(step, _attr(response, "model") or params.get("model"), _attr(response, "usage"), start)
        return response

    def _add(self, step: str, model: str | None, usage, start: float, error: str | None = None) -> None:
        entry = {
            "step": step,
            "model": model,
            "input_tokens": _int_or_none(_attr(usage, "input_tokens")) if usage is not None else None,
            "output_tokens": _int_or_none(_attr(usage, "output_tokens")) if usage is not None else None,
            "cache_creation_input_tokens": _int_or_none(_attr(usage, "cache_creation_input_tokens")) if usage is not None else None,
            "cache_read_input_tokens": _int_or_none(_attr(usage, "cache_read_input_tokens")) if usage is not None else None,
            "latency_ms": max(0, int(round((self.clock() - start) * 1000))),
            "replayed": self.replayed,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if error is not None:
            entry["error"] = error
        self.entries.append(entry)


def classify_steps(_i: int) -> str:
    return "classify"


def extract_steps(i: int) -> str:
    return "extract" if i == 0 else "extract_repair"


def append_entries(doc, entries: list[dict]) -> None:
    """Add entries to doc.model_usage_json (no commit; the caller's transaction saves it)."""
    if not entries:
        return
    existing = json.loads(doc.model_usage_json) if doc.model_usage_json else []
    doc.model_usage_json = json.dumps(existing + entries, separators=(",", ":"))


# ---- Cost and totals ------------------------------------------------------------------

def entry_cost(entry: dict) -> Decimal | None:
    """Estimated USD for one call, or None when the model has no price in config."""
    prices = config.MODEL_PRICES_USD_PER_MTOK.get(entry.get("model") or "")
    if prices is None:
        return None
    return (Decimal(entry.get("input_tokens") or 0) * Decimal(prices["input"])
            + Decimal(entry.get("output_tokens") or 0) * Decimal(prices["output"])
            + Decimal(entry.get("cache_creation_input_tokens") or 0) * Decimal(prices["cache_write_5m"])
            + Decimal(entry.get("cache_read_input_tokens") or 0) * Decimal(prices["cache_read"])) / Decimal(1_000_000)


def prices_payload() -> dict:
    return {"usd_per_million_tokens": config.MODEL_PRICES_USD_PER_MTOK,
            "checked_on": config.MODEL_PRICES_CHECKED_ON, "source": config.MODEL_PRICES_SOURCE,
            "verified": True}


def _since_start(since: date | None) -> str | None:
    return datetime.combine(since, datetime.min.time(), tzinfo=timezone.utc).isoformat(timespec="seconds") if since else None


def _money(d: Decimal) -> str:
    return f"{d:.6f}"


def _summarize(entries: list[dict]) -> dict:
    latencies = [e["latency_ms"] for e in entries if isinstance(e.get("latency_ms"), int)]
    cost, live_cost, unpriced = Decimal(0), Decimal(0), set()
    for e in entries:
        c = entry_cost(e)
        if c is None:
            unpriced.add(e.get("model") or "unknown")
            continue
        cost += c
        if not e.get("replayed"):
            live_cost += c
    return {
        "calls": len(entries),
        "live_calls": sum(1 for e in entries if not e.get("replayed")),
        "replayed_calls": sum(1 for e in entries if e.get("replayed")),
        "failed_calls": sum(1 for e in entries if e.get("error")),
        "input_tokens": sum(e.get("input_tokens") or 0 for e in entries),
        "output_tokens": sum(e.get("output_tokens") or 0 for e in entries),
        "median_latency_ms": int(statistics.median(latencies)) if latencies else None,
        "estimated_cost_usd": _money(cost),
        "estimated_cost_usd_live_calls": _money(live_cost),
        "unpriced_models": sorted(unpriced),
    }


def pipeline_totals(db: Session, since: date | None = None) -> dict:
    """Totals by step over every recorded call made on or after `since` (UTC date)."""
    from models import Document

    start = _since_start(since)
    entries: list[dict] = []
    documents = 0
    for (raw,) in db.execute(select(Document.model_usage_json).where(Document.model_usage_json.is_not(None))):
        try:
            doc_entries = [e for e in json.loads(raw) if isinstance(e, dict)]
        except (TypeError, ValueError):
            continue
        if start:
            doc_entries = [e for e in doc_entries if (e.get("at") or "") >= start]
        if doc_entries:
            documents += 1
            entries.extend(doc_entries)

    steps = sorted({e.get("step") or "unknown" for e in entries},
                   key=lambda s: (PIPELINE_STEPS.index(s) if s in PIPELINE_STEPS else len(PIPELINE_STEPS), s))
    total = _summarize(entries)
    per_doc = (Decimal(total["estimated_cost_usd"]) / documents) if documents else None
    return {
        "since": since.isoformat() if since else None,
        "documents": documents,
        "by_step": {s: _summarize([e for e in entries if (e.get("step") or "unknown") == s]) for s in steps},
        "total": total,
        "estimated_cost_usd_per_document": _money(per_doc) if per_doc is not None else None,
        "prices": prices_payload(),
    }
