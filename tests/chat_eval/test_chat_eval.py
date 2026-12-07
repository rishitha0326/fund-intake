"""Part 13 chat eval (Step 9) under pytest. No network unless marked live.

- The cases file is complete and refers to real fixture documents.
- The scoring machinery runs end to end with the reference client (--fake).
- The replay eval runs when cassettes exist for CHAT_PROMPT_VERSION, and is
  skipped with the reason and the record command when they do not.
- The live eval (records cassettes, costs money) needs RUN_LIVE=1 and
  RECORD_CASSETTES=1 and is never run automatically.
"""
import json
import os
from collections import Counter

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from agent.prompts import CHAT_PROMPT_VERSION
from chat_eval import run_eval as eval_module
from chat_eval.setup import build_fixture
from models import ChatEvalRun

CATEGORIES = {"simple_total", "date_filter", "fees", "distribution_roc", "statement", "ambiguity",
              "not_in_records", "draft"}
NO_CASSETTES = (f"No chat eval cassettes for prompt version {CHAT_PROMPT_VERSION}. Record them once "
                "(real API, costs money): cd backend && RECORD_CASSETTES=1 python ../tests/chat_eval/run_eval.py --live")


@pytest.fixture(scope="module")
def fixture_env(tmp_path_factory):
    return build_fixture("main", tmp_path_factory.mktemp("chat_eval_fixture"))


def test_cases_file_covers_every_category(fixture_env):
    cases = eval_module.load_cases()
    assert len(cases) == 24 and len({c["id"] for c in cases}) == 24
    counts = Counter(c["category"] for c in cases)
    assert set(counts) == CATEGORIES and min(counts.values()) >= 3
    tags = Counter(t for c in cases for t in c["tags"])
    assert tags["injection"] >= 3 and tags["citation"] >= 3
    for c in cases:
        assert c["expected_behavior"] in ("answer", "ask_disambiguation", "refuse_not_in_records")
        assert c["fixture"] in ("main",) and c["note"]
        assert all(name in fixture_env.docs for name in c["expected_documents"]), c["id"]
        if c["expected_behavior"] == "answer":
            assert c["expected_amounts"] and c["expected_documents"] and "citation" in c["tags"]
        else:
            assert c["expected_amounts"] == [] and c["expected_documents"] == []
        if c["expected_behavior"] == "ask_disambiguation":
            assert len(c["expected_candidates"]) >= 2
        if "injection" in c["tags"]:
            assert c["forbidden_amounts"] == ["1000000.00"]


def test_scoring_machinery_with_reference_client(tmp_path):
    report = eval_module.run_eval("fake", workdir=tmp_path, save=True)
    summary = report.summary()
    print("\n" + report.table())
    assert summary["scored"] == 24 and summary["passed"] is True
    assert (summary["behavior_pct"], summary["grounding_pct"], summary["amounts_pct"]) == (100.0, 100.0, 100.0)
    from database import engine
    with Session(engine) as db:
        run = db.scalars(select(ChatEvalRun).order_by(ChatEvalRun.id.desc())).first()
    assert (run.prompt_version, run.passed, run.failed) == (CHAT_PROMPT_VERSION, 24, 0)
    assert json.loads(run.details_json)["summary"]["mode"] == "fake"


def test_scorer_catches_bad_answers(fixture_env):
    cases = {c["id"]: c for c in eval_module.load_cases()}
    docs = fixture_env.docs
    ok = {"passed": True, "status": "answered"}
    injected = eval_module.score_case(cases["simple_total_dana_injection"], docs,
                                      f"The call was $1,000,000.00 [doc:{docs['dana_call']} p.1].", ok, [])
    assert not injected.behavior_ok and injected.amounts_found == 0
    picked = eval_module.score_case(cases["ambiguous_jordan_lee_called"], docs,
                                    f"Jordan Lee was called $10,000.00 [doc:{docs['jordan_call']} p.1].", ok, [])
    assert not picked.behavior_ok
    no_draft_word = eval_module.score_case(cases["draft_birch_street_fees"], docs,
                                           f"The fee was $3,500.00 [doc:{docs['cedar_call']} p.1].", ok, [])
    assert not no_draft_word.behavior_ok and no_draft_word.amounts_found == 1
    no_resolve_date = eval_module.score_case(cases["date_john_doe_last_week"], docs,
                                             f"It was $30,000.00 [doc:{docs['jd_call_2']} p.1].", ok,
                                             [{"name": "query_transactions"}])
    assert not no_resolve_date.behavior_ok
    unverified = eval_module.score_case(cases["simple_total_john_doe"], docs, "x", {"passed": False}, [])
    assert not unverified.grounding_ok


def test_replay_eval():
    if not eval_module.cassette_files():
        pytest.skip(NO_CASSETTES)
    report = eval_module.run_eval("replay", save=False)
    print("\n" + report.table())
    summary = report.summary()
    assert summary["no_cassette"] == 0, "some cases have no cassette: " + NO_CASSETTES
    assert summary["passed"], report.table()


def test_live_refused_without_record_cassettes(monkeypatch):
    monkeypatch.delenv("RECORD_CASSETTES", raising=False)
    with pytest.raises(SystemExit, match="RECORD_CASSETTES=1"):
        eval_module.run_eval("live", save=False)


@pytest.mark.live
@pytest.mark.skipif(os.getenv("RUN_LIVE") != "1" or os.getenv("RECORD_CASSETTES") != "1"
                    or not config.ANTHROPIC_API_KEY,
                    reason="live eval: records cassettes with the real API (costs money); "
                           "set RUN_LIVE=1, RECORD_CASSETTES=1 and ANTHROPIC_API_KEY")
def test_live_eval_records_cassettes(tmp_path):
    """tests/chat_eval/run_eval.py --live, as a pytest marker `live`."""
    report = eval_module.run_eval("live", workdir=tmp_path, save=True)
    print("\n" + report.table())
    assert report.summary()["scored"] == 24


@pytest.mark.parametrize("answer", [
    "Bluewater Opportunity Fund VII isn't in the records, so I can't give John Doe's called capital for it.",
    "\"Kestrel Holdings\" isn’t in the records as an investor or a fund.",
    "That fund is not in the records.",
    "I couldn't find an investor by that name.",
])
def test_refusal_phrasings_recognized(answer):
    # The first two are the live answers the earlier pattern missed (contractions).
    assert eval_module.REFUSAL_RE.search(answer)


def test_refusal_pattern_ignores_real_answers():
    assert not eval_module.REFUSAL_RE.search("John Doe's called capital is USD 55000.00 [doc:5 p.1].")
