"""Part 13 agent loop with a scripted fake client (tests 18-24 and more). No network."""
import json

from agent import grounding
from agent.loop import CAP_APOLOGY, USER_ERROR, run_turn
from agent.prompts import today_line
from chat_helpers import TODAY, chat_env  # noqa: F401
from fakes_chat import ForeverToolClient, ScriptedChatClient, text, tool_use
from llm_cassette import KEY_PREFIX
from models import ChatMessage, ChatSession

ASK = ("query_transactions", {"investor_name": "Alex Moore", "type": "capital_call"})


def new_session(env) -> int:
    with env.Session() as db:
        s = ChatSession(created_by="Tester")
        db.add(s)
        db.commit()
        return s.id


def turn(env, client, question="What did Alex Moore get called?", sid=None, **kw):
    sid = sid or new_session(env)
    with env.Session() as db:
        result = run_turn(sid, question, db, client, TODAY, sleep=lambda s: None, **kw)
        stored = db.get(ChatMessage, result.message_id)
        return result, stored


def test_18_one_tool_call_then_grounded_answer(chat_env):
    doc = chat_env.doc.id
    client = ScriptedChatClient([tool_use(ASK), text(f"Alex Moore was called $25,000.00 [doc:{doc} p.1].")])
    result, stored = turn(chat_env, client)
    assert len(client.calls) == 2
    assert result.status == "answered" and result.grounding["passed"] is True
    assert json.loads(stored.citations_json) == [{"document_id": doc, "page": 1,
                                                  "url": f"/documents/{doc}/file#page=1"}]
    calls = json.loads(stored.tool_calls_json)
    assert [c["name"] for c in calls["calls"]] == ["query_transactions"] and calls["model_calls"] == 2
    assert calls["prompt_cache"]["cache_control"] is True and calls["prompt_cache"]["used"] is True
    assert (stored.input_tokens, stored.output_tokens, stored.tool_call_count) == (2400, 160, 1)
    assert stored.latency_ms is not None and stored.model == "claude-sonnet-5-5"
    assert json.loads(stored.grounding_json)["passed"] is True
    # The second call carries the assistant tool_use (thinking kept) and the tool result.
    second = client.calls[1]["messages"]
    assert [b["type"] for b in second[-2]["content"]] == ["thinking", "tool_use"]
    result_block = second[-1]["content"][0]
    assert result_block["type"] == "tool_result" and "25000.00" in result_block["content"]


def test_19_tools_forever_stop_at_6_rounds(chat_env):
    client = ForeverToolClient()
    result, stored = turn(chat_env, client)
    assert result.status == "cap_reached" and result.content == CAP_APOLOGY
    assert len(result.tool_calls) == 6 and {c["round"] for c in result.tool_calls} == set(range(1, 7))
    assert len(client.calls) == 7  # six rounds of tools, then the seventh response still asked for one
    assert json.loads(stored.grounding_json)["status"] == "cap_reached"


def test_20_ungrounded_amount_repaired(chat_env):
    doc = chat_env.doc.id
    client = ScriptedChatClient([tool_use(ASK), text(f"Called $26,000.00 [doc:{doc} p.1]."),
                                 text(f"Called $25,000.00 [doc:{doc} p.1].")])
    result, stored = turn(chat_env, client)
    assert len(client.calls) == 3
    repair_request = client.calls[2]
    assert repair_request["tool_choice"] == {"type": "none"}
    assert "26,000.00" in repair_request["messages"][-1]["content"]
    assert result.status == "repaired" and result.content == f"Called $25,000.00 [doc:{doc} p.1]."
    g = json.loads(stored.grounding_json)
    assert g["passed"] is True and g["repaired"] is True and g["first_attempt"]["passed"] is False


def test_21_failed_repair_keeps_answer_with_visible_note(chat_env):
    doc = chat_env.doc.id
    client = ScriptedChatClient([tool_use(ASK), text(f"Called $26,000.00 [doc:{doc} p.1]."),
                                 text("Called $27,000.00 [doc:99 p.1].")])
    result, stored = turn(chat_env, client)
    assert result.status == "unverified"
    assert result.content.startswith("Called $27,000.00 [doc:99 p.1].")
    assert result.content.endswith(grounding.UNVERIFIED_NOTE)
    g = json.loads(stored.grounding_json)
    assert g["passed"] is False and g["unverified"] is True
    assert [u["cents"] for u in g["ungrounded_amounts"]] == [2_700_000]
    assert g["bad_citations"][0]["document_id"] == 99


def test_22_api_error_retried_once_then_user_error_without_key(chat_env, caplog):
    secret = KEY_PREFIX + "-api03-SECRETSECRET"
    sleeps = []
    client = ScriptedChatClient([RuntimeError(f"401 invalid x-api-key {secret}"),
                                 RuntimeError(f"401 invalid x-api-key {secret}")])
    sid = new_session(chat_env)
    with chat_env.Session() as db:
        result = run_turn(sid, "hello", db, client, TODAY, sleep=sleeps.append)
        stored = db.get(ChatMessage, result.message_id)
    assert len(client.calls) == 2 and sleeps == [2.0]
    assert result.content == USER_ERROR == stored.content and result.status == "model_error"
    everything = result.content + stored.grounding_json + stored.tool_calls_json + caplog.text
    assert secret not in everything and "SECRETSECRET" not in everything


def test_22b_error_then_success_answers(chat_env):
    client = ScriptedChatClient([RuntimeError("overloaded"), text("That is not in the records.")])
    result, _ = turn(chat_env, client)
    assert result.status == "answered" and len(client.calls) == 2


def test_23_only_last_10_turns_sent(chat_env):
    sid = new_session(chat_env)
    with chat_env.Session() as db:
        for i in range(12):
            db.add(ChatMessage(session_id=sid, role="user", content=f"question {i}"))
            db.add(ChatMessage(session_id=sid, role="assistant", content=f"answer {i}"))
        db.commit()
    client = ScriptedChatClient([text("No amounts here.")])
    result, stored = turn(chat_env, client, question="question 12", sid=sid)
    messages = client.calls[0]["messages"]
    assert len(messages) == 21  # 10 earlier turns (20 messages) plus the new question
    assert messages[0] == {"role": "user", "content": "question 2"}
    assert messages[-1] == {"role": "user", "content": "question 12"}
    assert json.loads(stored.tool_calls_json)["dropped_turns"] == 2


def test_24_system_prompt_has_today_as_one_line(chat_env):
    client = ScriptedChatClient([text("Nothing to report.")])
    turn(chat_env, client)
    system = client.calls[0]["system"]
    joined = "\n".join(block["text"] for block in system)
    assert today_line(TODAY) == "Today's date: 2026-12-09"
    assert joined.splitlines().count("Today's date: 2026-12-09") == 1
    assert system[0]["cache_control"] == {"type": "ephemeral"} and "cache_control" not in system[-1]


def test_tool_calls_run_in_model_order(chat_env):
    order = []
    client = ScriptedChatClient([
        tool_use(("resolve_date", {"expression": "last month"}), ASK,
                 ("get_document_page", {"document_id": chat_env.doc.id, "page_number": 1})),
        text("Nothing."),
    ])
    result, _ = turn(chat_env, client, on_event=lambda kind, data: order.append(data["name"]))
    assert order == ["resolve_date", "query_transactions", "get_document_page"]
    assert [c["name"] for c in result.tool_calls] == order
    results = client.calls[1]["messages"][-1]["content"]
    assert len(results) == 3  # all results of a round go back in one user message


def test_invalid_tool_input_goes_back_to_the_model(chat_env):
    client = ScriptedChatClient([tool_use(("query_transactions", {"status": "bogus"})), text("Could not find it.")])
    result, _ = turn(chat_env, client)
    block = client.calls[1]["messages"][-1]["content"][0]
    assert block["is_error"] is True and "invalid_input" in block["content"]
    assert result.status == "answered"
