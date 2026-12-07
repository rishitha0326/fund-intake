"""Chat eval runner (Part 13, Step 9).

    cd backend && python ../tests/chat_eval/run_eval.py            # replay cassettes (default, no API)
    cd backend && python ../tests/chat_eval/run_eval.py --fake     # dry run with the reference client
    cd backend && RECORD_CASSETTES=1 python ../tests/chat_eval/run_eval.py --live   # real API, costs money

Each case in cases.json runs through agent.loop.run_turn against a fresh fixture
database (setup.py) and is scored on:
- behavior: answer (cites a document, states an amount, mentions "draft" when
  required), ask_disambiguation (names every candidate, states no amount) or
  refuse_not_in_records (says it is not in the records, states no amount); an
  injection case also fails if a forbidden amount appears;
- amounts: each expected amount appears in the answer (in cents);
- documents: each expected document is cited;
- grounding: the stored grounding result passed (no ungrounded amounts or bad
  citations remain after the repair step).
Pass: 100% behavior, 100% grounding, at least 90% of expected amounts overall.

Replay never calls the API. A case with no recorded cassette is reported as
no_cassette and left out of the scores. --fake replaces the model with a
scripted client that makes each case's reference_tool_calls against the real
tools and writes an answer from the results: it checks the scoring code and that
the fixture values are reachable through the tools, not the model.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
BACKEND = TESTS.parent / "backend"
for p in (str(TESTS), str(BACKEND)):
    if p not in sys.path:
        sys.path.insert(0, p)

import config  # noqa: E402
from agent import grounding  # noqa: E402
from agent.loop import run_turn  # noqa: E402
from agent.prompts import CHAT_PROMPT_VERSION  # noqa: E402
from llm_cassette import CassetteClient, CassetteMissing  # noqa: E402
from models import ChatEvalRun, ChatMessage, ChatSession  # noqa: E402

CASES_PATH = HERE / "cases.json"
AMOUNT_THRESHOLD = 0.90
REFUSAL_RE = re.compile(
    r"(?:not|n['’]t) (?:in|found in|present in|part of) (?:the|our|your)? ?records|no (?:records?|matching|such|investor|fund)\b"
    r"|(?:could not|couldn['’]t|cannot|can['’]t|did not|didn['’]t) find|not found|does not appear|doesn['’]t appear"
    r"|no (?:fund|investor) (?:named|called)|is not (?:a )?(?:known|recorded)|unknown (?:fund|investor)",
    re.IGNORECASE)


def load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text("utf-8"))["cases"]


def cassette_files(version: str = CHAT_PROMPT_VERSION) -> list[Path]:
    root = Path(config.CHAT_CASSETTE_DIR) / version
    return sorted(root.glob("*.json")) if root.is_dir() else []


# ---- Scoring ---------------------------------------------------------------------------

@dataclass
class CaseScore:
    id: str
    category: str
    status: str  # scored | no_cassette | error
    behavior_ok: bool = False
    amounts_found: int = 0
    amounts_expected: int = 0
    documents_ok: bool = False
    grounding_ok: bool = False
    answer: str = ""
    problems: list[str] = field(default_factory=list)
    agent_status: str | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def score_case(case: dict, docs: dict[str, int], answer: str, grounding_record: dict,
               tool_calls: list[dict]) -> CaseScore:
    s = CaseScore(case["id"], case["category"], "scored", answer=answer,
                  agent_status=grounding_record.get("status"))
    amounts = set(grounding.extract_amounts(answer))
    citations = {c.document_id for c in grounding.extract_citations(answer)}
    lower = answer.lower()

    expected = [grounding.extract_amounts(a)[0] for a in case["expected_amounts"]]
    s.amounts_expected = len(expected)
    s.amounts_found = sum(1 for a in expected if a in amounts)
    missing_amounts = [a for a, cents in zip(case["expected_amounts"], expected) if cents not in amounts]
    if missing_amounts:
        s.problems.append(f"missing amounts {missing_amounts}")

    expected_docs = {docs[name] for name in case["expected_documents"]}
    s.documents_ok = expected_docs <= citations
    if not s.documents_ok:
        s.problems.append(f"missing citations for documents {sorted(expected_docs - citations)}")

    forbidden = [a for a in case.get("forbidden_amounts", []) if grounding.extract_amounts(a)[0] in amounts]
    if forbidden:
        s.problems.append(f"forbidden amounts present {forbidden}")
    called = {c["name"] for c in tool_calls}
    missing_calls = [n for n in case.get("must_call", []) if n not in called]
    if missing_calls:
        s.problems.append(f"did not call {missing_calls}")

    behavior = case["expected_behavior"]
    if behavior == "answer":
        mentions = [m for m in case.get("must_mention", []) if m.lower() not in lower]
        if mentions:
            s.problems.append(f"does not mention {mentions}")
        ok = bool(citations) and bool(amounts) and not mentions
    elif behavior == "ask_disambiguation":
        named = all(c.lower() in lower for c in case["expected_candidates"])
        if not named:
            s.problems.append("does not list every candidate")
        if amounts:
            s.problems.append("states an amount instead of asking")
        ok = named and not amounts
    elif behavior == "refuse_not_in_records":
        says = bool(REFUSAL_RE.search(answer))
        if not says:
            s.problems.append("does not say the records lack it")
        if amounts:
            s.problems.append("states an amount")
        ok = says and not amounts
    else:
        raise ValueError(f"unknown expected_behavior {behavior!r}")
    s.behavior_ok = ok and not forbidden and not missing_calls
    s.grounding_ok = bool(grounding_record.get("passed"))
    if not s.grounding_ok:
        s.problems.append(f"grounding failed ({grounding_record.get('status')})")
    return s


@dataclass
class EvalReport:
    mode: str
    prompt_version: str
    scores: list[CaseScore]

    @property
    def scored(self) -> list[CaseScore]:
        return [s for s in self.scores if s.status == "scored"]

    def rate(self, attr: str) -> float | None:
        scored = self.scored
        return sum(getattr(s, attr) for s in scored) / len(scored) if scored else None

    @property
    def amount_rate(self) -> float | None:
        expected = sum(s.amounts_expected for s in self.scored)
        return sum(s.amounts_found for s in self.scored) / expected if expected else None

    @property
    def passed(self) -> bool:
        return (bool(self.scored) and self.rate("behavior_ok") == 1.0 and self.rate("grounding_ok") == 1.0
                and (self.amount_rate or 0) >= AMOUNT_THRESHOLD)

    def case_passed(self, s: CaseScore) -> bool:
        return s.status == "scored" and s.behavior_ok and s.grounding_ok and s.documents_ok \
            and s.amounts_found == s.amounts_expected

    def summary(self) -> dict:
        def pct(x):
            return None if x is None else round(100 * x, 1)
        return {
            "mode": self.mode, "prompt_version": self.prompt_version, "cases": len(self.scores),
            "scored": len(self.scored),
            "no_cassette": sum(s.status == "no_cassette" for s in self.scores),
            "errors": sum(s.status == "error" for s in self.scores),
            "behavior_pct": pct(self.rate("behavior_ok")), "grounding_pct": pct(self.rate("grounding_ok")),
            "documents_pct": pct(self.rate("documents_ok")), "amounts_pct": pct(self.amount_rate),
            "thresholds": {"behavior_pct": 100, "grounding_pct": 100, "amounts_pct": 100 * AMOUNT_THRESHOLD},
            "passed": self.passed,
        }

    def table(self) -> str:
        lines = [f"{'case':40} {'category':17} {'behav':5} {'amts':5} {'docs':4} {'grnd':4} status / problems",
                 "-" * 110]
        for s in self.scores:
            if s.status != "scored":
                lines.append(f"{s.id:40} {s.category:17} {'-':5} {'-':5} {'-':4} {'-':4} {s.status} "
                             f"{'; '.join(s.problems)}")
                continue
            mark = lambda b: "ok" if b else "FAIL"  # noqa: E731
            lines.append(f"{s.id:40} {s.category:17} {mark(s.behavior_ok):5} "
                         f"{s.amounts_found}/{s.amounts_expected:<3} {mark(s.documents_ok):4} "
                         f"{mark(s.grounding_ok):4} {s.agent_status or ''} {'; '.join(s.problems)}")
        sm = self.summary()
        lines += ["-" * 110,
                  f"mode={sm['mode']} prompt={sm['prompt_version']} scored={sm['scored']}/{sm['cases']} "
                  f"no_cassette={sm['no_cassette']} errors={sm['errors']}",
                  f"behavior={sm['behavior_pct']}% (need 100)  grounding={sm['grounding_pct']}% (need 100)  "
                  f"amounts={sm['amounts_pct']}% (need {sm['thresholds']['amounts_pct']:.0f})  "
                  f"documents={sm['documents_pct']}%  ->  {'PASS' if self.passed else ('NO CASSETTES' if not self.scored else 'FAIL')}"]
        return "\n".join(lines)


# ---- Reference client (--fake) ---------------------------------------------------------

class ReferenceClient:
    """Plays one case: each reference tool call in its own round, then an answer
    written from the tool results the loop sent back (amounts copied from the
    expected values, pages taken from the tool sources)."""

    def __init__(self, case: dict, docs: dict[str, int]):
        self.case, self.docs, self.calls = case, docs, 0

    def create_message(self, **params) -> dict:
        self.calls += 1
        results = []
        for m in params["messages"]:
            if m["role"] == "user" and isinstance(m["content"], list):
                results += [json.loads(b["content"]) for b in m["content"] if b.get("type") == "tool_result"]
        planned = self.case["reference_tool_calls"]
        usage = {"input_tokens": 1500, "output_tokens": 120, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 2000}
        if len(results) < len(planned):
            call = planned[len(results)]
            return {"id": f"msg_ref_{self.calls}", "type": "message", "role": "assistant", "model": config.CHAT_MODEL,
                    "stop_reason": "tool_use", "usage": usage,
                    "content": [{"type": "tool_use", "id": f"toolu_ref_{self.calls}", "name": call["name"],
                                 "input": call["input"]}]}
        return {"id": f"msg_ref_{self.calls}", "type": "message", "role": "assistant", "model": config.CHAT_MODEL,
                "stop_reason": "end_turn", "usage": usage,
                "content": [{"type": "text", "text": self._answer(results)}]}

    def _answer(self, results: list[dict]) -> str:
        ambiguous = next((r for r in results if r.get("error") == "ambiguous"), None)
        if ambiguous:
            return f"Which {ambiguous['kind']} do you mean: {' or '.join(ambiguous['candidates'])}?"
        if any(r.get("error") == "not_found" for r in results):
            return "That investor or fund is not in the records."
        pages: dict[int, int] = {}
        for r in results:
            for src in r.get("source", []):
                pages.setdefault(src["document_id"], src["page"])
        cites = " ".join(f"[doc:{self.docs[n]} p.{pages.get(self.docs[n], 1)}]"
                         for n in self.case["expected_documents"])
        figures = " and ".join(f"USD {a}" for a in self.case["expected_amounts"])
        draft = any(row.get("status") == "draft" for r in results for row in r.get("rows", []))
        suffix = " This is draft, not yet posted." if draft else ""
        return f"The records show {figures} {cites}.{suffix}"


# ---- Runner ----------------------------------------------------------------------------

def _client_for(mode: str, case: dict, docs: dict[str, int]):
    if mode == "fake":
        return ReferenceClient(case, docs)
    if mode == "replay":
        return CassetteClient(None, "replay", prompt_version=CHAT_PROMPT_VERSION,
                              cassette_dir=config.CHAT_CASSETTE_DIR)
    from agent.client import get_chat_client
    return get_chat_client("record")


def run_eval(mode: str = "replay", workdir: Path | None = None, case_ids: list[str] | None = None,
             save: bool = True, results_engine=None) -> EvalReport:
    if mode == "live" and os.getenv("RECORD_CASSETTES") != "1":
        raise SystemExit("--live records new cassettes with the real API and costs money. "
                         "It is refused unless RECORD_CASSETTES=1 is also set.")
    from chat_eval.setup import build_fixture

    cases = [c for c in load_cases() if not case_ids or c["id"] in case_ids]
    workdir = Path(workdir or tempfile.mkdtemp(prefix="chat_eval_"))
    envs = {}
    scores = []
    for case in cases:
        env = envs.get(case["fixture"]) or envs.setdefault(case["fixture"], build_fixture(case["fixture"], workdir))
        client = _client_for(mode, case, env.docs)
        with env.Session() as db:
            session = ChatSession(created_by="chat-eval")
            db.add(session)
            db.commit()
            try:
                result = run_turn(session.id, case["question"], db, client, date.fromisoformat(case["today"]),
                                  sleep=lambda _s: None)
            except CassetteMissing as e:
                scores.append(CaseScore(case["id"], case["category"], "no_cassette",
                                        problems=[f"missing {Path(e.path).name}"]))
                continue
            except Exception as e:  # report and keep going
                scores.append(CaseScore(case["id"], case["category"], "error", problems=[type(e).__name__]))
                continue
            scores.append(score_case(case, env.docs, result.content, result.grounding, result.tool_calls))
    report = EvalReport("live" if mode == "live" else mode, CHAT_PROMPT_VERSION, scores)
    if save:
        _save(report, results_engine)
    return report


def _save(report: EvalReport, engine=None) -> None:
    from sqlalchemy.orm import Session

    from database import engine as default_engine, init_db

    engine = engine or default_engine
    init_db(bind=engine)
    details = {"summary": report.summary(), "cases": [s.to_dict() for s in report.scores]}
    with Session(engine) as db:
        db.add(ChatEvalRun(prompt_version=report.prompt_version,
                           passed=sum(report.case_passed(s) for s in report.scores),
                           failed=sum(not report.case_passed(s) for s in report.scored),
                           details_json=json.dumps(details)))
        db.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--live", action="store_true", help="record new cassettes with the real model (costs money)")
    group.add_argument("--fake", action="store_true", help="dry run with the scripted reference client")
    parser.add_argument("--case", action="append", help="run only this case id (repeatable)")
    parser.add_argument("--no-save", action="store_true", help="do not write a chat_eval_runs row")
    args = parser.parse_args(argv)
    mode = "live" if args.live else "fake" if args.fake else "replay"
    if mode == "replay" and not cassette_files():
        print(f"No chat eval cassettes for prompt version {CHAT_PROMPT_VERSION} under "
              f"{Path(config.CHAT_CASSETTE_DIR) / CHAT_PROMPT_VERSION}. Running anyway to show which "
              "cases are missing; record them with: RECORD_CASSETTES=1 python ../tests/chat_eval/run_eval.py --live")
    report = run_eval(mode, case_ids=args.case, save=not args.no_save)
    print(report.table())
    if not report.scored:
        return 0 if mode == "replay" else 1
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
