"""The chat agent loop (Part 13, Step 4).

run_turn saves the user message, sends the last CHAT_HISTORY_TURNS turns plus
the new question to the model with the tools, runs the tools the model asks
for (in the order given, one at a time), stops when the model answers without
tool calls or after CHAT_MAX_TOOL_ROUNDS rounds, checks the answer (grounding.py),
makes at most one repair call, and saves the assistant message with citations,
tool calls, the grounding result, token counts and latency.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from agent import grounding, prompts, tools
from llm_cassette import CassetteMissing, redact_api_keys, to_jsonable
from models import ChatMessage

log = logging.getLogger("agent.loop")

USER_ERROR = "The assistant could not answer right now. Please try again."
CAP_APOLOGY = ("Sorry, I could not answer this question with the available records. "
               "Try asking a narrower question.")
REFUSAL_TEXT = "Sorry, I can't help with that request."

EventSink = Callable[[str, dict], None]


class ModelUnavailable(Exception):
    pass


@dataclass
class TurnResult:
    message_id: int
    session_id: int
    content: str
    citations: list[dict]
    grounding: dict
    tool_calls: list[dict]
    model_calls: int
    input_tokens: int
    output_tokens: int
    latency_ms: int
    status: str  # answered | repaired | unverified | cap_reached | model_error | refused
    extra: dict = field(default_factory=dict)


def citation_url(document_id: int, page: int) -> str:
    return f"/documents/{document_id}/file#page={page}"


def citations_payload(answer: str) -> list[dict]:
    return [{"document_id": c.document_id, "page": c.page, "url": citation_url(c.document_id, c.page)}
            for c in grounding.extract_citations(answer)]


# ---- Request building ------------------------------------------------------------------

def build_history(db: Session, session_id: int, exclude_id: int) -> tuple[list[dict], int]:
    """Earlier complete turns (user question, assistant answer) as plain text
    messages, the last CHAT_HISTORY_TURNS of them. Returns (messages, dropped turns)."""
    rows = list(db.scalars(select(ChatMessage).where(ChatMessage.session_id == session_id,
                                                     ChatMessage.id != exclude_id)
                           .order_by(ChatMessage.id)))
    turns: list[tuple[str, str]] = []
    pending_user: str | None = None
    for m in rows:
        if m.role == "user":
            pending_user = m.content
        elif pending_user is not None:
            turns.append((pending_user, m.content))
            pending_user = None
    dropped = max(0, len(turns) - config.CHAT_HISTORY_TURNS)
    kept = turns[dropped:]
    messages = []
    for question, answer in kept:
        messages.append({"role": "user", "content": question})
        messages.append({"role": "assistant", "content": answer})
    return messages, dropped


def _param_block(block: dict) -> dict | None:
    """An assistant response block in request form (unknown fields and nulls removed)."""
    kind = block.get("type")
    if kind == "text":
        return {"type": "text", "text": block.get("text", "")}
    if kind == "tool_use":
        return {"type": "tool_use", "id": block["id"], "name": block["name"], "input": block.get("input") or {}}
    if kind == "thinking":
        return {"type": "thinking", "thinking": block.get("thinking", ""), "signature": block.get("signature", "")}
    if kind == "redacted_thinking":
        return {"type": "redacted_thinking", "data": block.get("data", "")}
    return {k: v for k, v in block.items() if v is not None}


def _request(messages: list[dict], today: date, **extra) -> dict:
    params = {
        "model": config.CHAT_MODEL,
        "max_tokens": config.CHAT_MAX_TOKENS,
        "system": prompts.system_blocks(today),
        "tools": tools.tool_definitions(),
        "messages": messages,
    }
    params.update(extra)
    return params


# ---- Model calls -----------------------------------------------------------------------

def _call_model(client, params: dict, sleep: Callable[[float], None]) -> dict:
    """One model call, streamed when the client can. An API error is retried
    once after CHAT_RETRY_DELAY_SECONDS; a second failure raises ModelUnavailable.
    A missing cassette is a setup problem, not an API error: it propagates."""
    method = getattr(client, "stream_message", None) or client.create_message
    for attempt in (1, 2):
        try:
            return to_jsonable(method(**params))
        except CassetteMissing:
            raise
        except Exception as e:
            log.warning("model call failed (attempt %d): %s", attempt,
                        redact_api_keys(f"{type(e).__name__}: {e}")[:300])
            if attempt == 1:
                sleep(config.CHAT_RETRY_DELAY_SECONDS)
    raise ModelUnavailable()


def _text(response: dict) -> str:
    return "".join(b.get("text", "") for b in response.get("content") or [] if b.get("type") == "text").strip()


def _tool_uses(response: dict) -> list[dict]:
    return [b for b in response.get("content") or [] if b.get("type") == "tool_use"]


class _Usage:
    def __init__(self):
        self.input = self.output = self.cache_write = self.cache_read = 0
        self.model: str | None = None
        self.calls = 0

    def add(self, response: dict) -> None:
        u = response.get("usage") or {}
        self.input += u.get("input_tokens") or 0
        self.output += u.get("output_tokens") or 0
        self.cache_write += u.get("cache_creation_input_tokens") or 0
        self.cache_read += u.get("cache_read_input_tokens") or 0
        self.model = response.get("model") or self.model
        self.calls += 1


# ---- The turn --------------------------------------------------------------------------

def run_turn(session_id: int, user_message: str, db: Session, client, today: date, *,
             on_event: EventSink | None = None, sleep: Callable[[float], None] = time.sleep) -> TurnResult:
    started = time.monotonic()
    emit = on_event or (lambda kind, data: None)

    user = ChatMessage(session_id=session_id, role="user", content=user_message)
    db.add(user)
    db.commit()

    messages, dropped = build_history(db, session_id, exclude_id=user.id)
    if dropped:
        log.info("session %s: dropped %d older turn(s) from the model context", session_id, dropped)
    messages.append({"role": "user", "content": user_message})

    usage = _Usage()
    calls: list[dict] = []
    tool_results: list[dict] = []
    status = "answered"
    grounding_record: dict[str, Any]

    try:
        tool_rounds = 0
        while True:
            response = _call_model(client, _request(messages, today), sleep)
            usage.add(response)
            uses = _tool_uses(response)
            if response.get("stop_reason") == "refusal":
                answer, status = REFUSAL_TEXT, "refused"
                break
            if not uses:
                answer = _text(response)
                break
            if tool_rounds >= config.CHAT_MAX_TOOL_ROUNDS:
                log.warning("session %s: tool round cap (%d) reached", session_id, config.CHAT_MAX_TOOL_ROUNDS)
                answer, status = CAP_APOLOGY, "cap_reached"
                break
            tool_rounds += 1
            messages.append({"role": "assistant",
                             "content": [b for b in map(_param_block, response["content"]) if b]})
            result_blocks = []
            for use in uses:  # in the model's order, one at a time
                emit("tool", {"name": use["name"]})
                result = tools.run_tool(use["name"], use.get("input"), db, today)
                tool_results.append({"name": use["name"], "result": result})
                calls.append({"round": tool_rounds, "name": use["name"], "input": use.get("input"),
                              "error": result.get("error"), "source": result.get("source", [])})
                block = {"type": "tool_result", "tool_use_id": use["id"],
                         "content": json.dumps(result, ensure_ascii=False, default=str)}
                if result.get("error"):
                    block["is_error"] = True
                result_blocks.append(block)
            messages.append({"role": "user", "content": result_blocks})

        if status in ("cap_reached", "refused"):
            grounding_record = {**grounding.check_answer(answer, tool_results).to_dict(), "repaired": False,
                                "unverified": False, "status": status}
        else:
            first = grounding.check_answer(answer, tool_results)
            grounding_record = {**first.to_dict(), "repaired": False, "unverified": False}
            if not first.passed:
                messages.append({"role": "assistant",
                                 "content": [b for b in map(_param_block, response["content"]) if b]})
                messages.append({"role": "user", "content": prompts.repair_message(first.problems())})
                repair = _call_model(client, _request(messages, today, tool_choice={"type": "none"}), sleep)
                usage.add(repair)
                repaired_answer = _text(repair)
                second = grounding.check_answer(repaired_answer, tool_results)
                grounding_record = {**second.to_dict(), "repaired": True, "unverified": not second.passed,
                                    "first_attempt": first.to_dict(), "repair_problems": first.problems()}
                if second.passed:
                    answer, status = repaired_answer, "repaired"
                else:
                    answer = f"{repaired_answer}\n\n{grounding.UNVERIFIED_NOTE}".strip()
                    status = "unverified"
            grounding_record["status"] = status
    except ModelUnavailable:
        answer, status = USER_ERROR, "model_error"
        grounding_record = {"passed": False, "status": status, "repaired": False, "unverified": False,
                            "ungrounded_amounts": [], "bad_citations": [], "missing_citations": False,
                            "citations": []}

    citations = citations_payload(answer)
    latency_ms = int((time.monotonic() - started) * 1000)
    tool_log = {
        "calls": calls,
        "model_calls": usage.calls,
        "tool_rounds": len({c["round"] for c in calls}),
        "dropped_turns": dropped,
        "prompt_cache": {"cache_control": True,
                         "cache_creation_input_tokens": usage.cache_write,
                         "cache_read_input_tokens": usage.cache_read,
                         "used": usage.cache_read > 0},
    }
    assistant = ChatMessage(
        session_id=session_id, role="assistant", content=answer,
        citations_json=json.dumps(citations), tool_calls_json=json.dumps(tool_log, default=str),
        grounding_json=json.dumps(grounding_record), model=usage.model or config.CHAT_MODEL,
        input_tokens=usage.input, output_tokens=usage.output, latency_ms=latency_ms,
        tool_call_count=len(calls), cache_creation_input_tokens=usage.cache_write,
        cache_read_input_tokens=usage.cache_read, prompt_version=prompts.CHAT_PROMPT_VERSION,
    )
    db.add(assistant)
    db.commit()
    return TurnResult(
        message_id=assistant.id, session_id=session_id, content=answer, citations=citations,
        grounding=grounding_record, tool_calls=calls, model_calls=usage.calls,
        input_tokens=usage.input, output_tokens=usage.output, latency_ms=latency_ms, status=status,
        extra={"tool_results": tool_results, "dropped_turns": dropped},
    )
