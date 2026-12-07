"""Part 13 chat API with TestClient and the scripted fake client (tests 25-29 and more)."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

import config
from chat_helpers import chat_env  # noqa: F401
from conftest import without_reviewer
from database import get_db
from fakes_chat import ScriptedChatClient, text, tool_use
from main import app
from models import ChatMessage

H = {"X-Reviewer": "Dana"}
ASK = ("query_transactions", {"investor_name": "Alex Moore", "type": "capital_call"})


@pytest.fixture
def api(chat_env, monkeypatch):
    monkeypatch.setattr(config, "TODAY_OVERRIDE", date(2026, 12, 9))

    def _db():
        db = chat_env.Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _db
    yield TestClient(app, headers={"X-Reviewer": "tester"}), chat_env
    app.dependency_overrides.clear()


def grounded_script(doc_id):
    return [tool_use(ASK), text(f"Alex Moore was called $25,000.00 [doc:{doc_id} p.1].")]


def sse_events(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_25_create_session_and_ask(api, fake_chat):
    client, env = api
    fake_chat.client = ScriptedChatClient(grounded_script(env.doc.id))
    r = client.post("/chat/sessions", headers=H)
    assert r.status_code == 201 and r.json()["created_by"] == "Dana"
    sid = r.json()["id"]
    r = client.post(f"/chat/sessions/{sid}/messages", json={"content": "What was Alex Moore called?"}, headers=H)
    assert r.status_code == 200, r.text
    msg = r.json()
    assert msg["role"] == "assistant" and "$25,000.00" in msg["content"]
    assert msg["citations"] == [{"document_id": env.doc.id, "page": 1, "url": f"/documents/{env.doc.id}/file#page=1"}]
    assert msg["grounding"]["passed"] is True and msg["tool_call_count"] == 1
    history = client.get(f"/chat/sessions/{sid}/messages").json()
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[0]["content"] == "What was Alex Moore called?"


def test_26_sse_emits_tool_token_done_in_order(api, fake_chat):
    client, env = api
    fake_chat.client = ScriptedChatClient(grounded_script(env.doc.id))
    sid = client.post("/chat/sessions", headers=H).json()["id"]
    with client.stream("POST", f"/chat/sessions/{sid}/messages", json={"content": "Alex Moore calls?"},
                       headers={**H, "Accept": "text/event-stream"}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    events = sse_events(body)
    kinds = [k for k, _ in events]
    assert kinds[0] == "tool" and events[0][1] == {"name": "query_transactions"}  # name only, no arguments
    assert kinds[-1] == "done" and set(kinds[1:-1]) == {"token"}
    assert "".join(d["text"] for k, d in events if k == "token") == f"Alex Moore was called $25,000.00 [doc:{env.doc.id} p.1]."
    done = events[-1][1]
    assert done["grounding"] == {"passed": True, "repaired": False, "unverified": False, "status": "answered"}
    assert done["citations"][0]["url"] == f"/documents/{env.doc.id}/file#page=1"
    with env.Session() as db:
        assert db.get(ChatMessage, done["message_id"]).role == "assistant"
    # ?stream=true works too.
    fake_chat.client = ScriptedChatClient([text("That is not in the records.")])
    r = client.post(f"/chat/sessions/{sid}/messages?stream=true", json={"content": "Bluewater?"}, headers=H)
    assert [k for k, _ in sse_events(r.text)][-1] == "done"


def test_27_message_over_2000_chars_is_422(api, fake_chat):
    client, _ = api
    sid = client.post("/chat/sessions", headers=H).json()["id"]
    r = client.post(f"/chat/sessions/{sid}/messages", json={"content": "x" * 2001}, headers=H)
    assert r.status_code == 422
    assert client.post(f"/chat/sessions/{sid}/messages", json={"content": ""}, headers=H).status_code == 422
    assert fake_chat.client.calls == []


def test_28_session_over_100_turns_is_409(api, fake_chat):
    client, env = api
    sid = client.post("/chat/sessions", headers=H).json()["id"]
    with env.Session() as db:
        for i in range(100):
            db.add(ChatMessage(session_id=sid, role="user", content=f"q{i}"))
            db.add(ChatMessage(session_id=sid, role="assistant", content=f"a{i}"))
        db.commit()
    r = client.post(f"/chat/sessions/{sid}/messages", json={"content": "one more"}, headers=H)
    assert r.status_code == 409 and "100" in r.json()["detail"]
    assert fake_chat.client.calls == []


def test_29_usage_totals_without_content(api, fake_chat):
    client, env = api
    sid = client.post("/chat/sessions", headers=H).json()["id"]
    fake_chat.client = ScriptedChatClient(grounded_script(env.doc.id))
    client.post(f"/chat/sessions/{sid}/messages", json={"content": "SECRET QUESTION Alex"}, headers=H)
    fake_chat.client = ScriptedChatClient([tool_use(ASK), text(f"Called $9.99 [doc:{env.doc.id} p.1]."),
                                           text(f"Called $9.98 [doc:{env.doc.id} p.1].")])
    client.post(f"/chat/sessions/{sid}/messages", json={"content": "another"}, headers=H)
    r = client.get("/chat/usage", params={"since": "2000-01-01"})
    assert r.status_code == 200
    u = r.json()
    assert u["turns"] == 2
    assert u["input_tokens"] == 2400 + 3600 and u["output_tokens"] == 160 + 240
    assert u["cache_read_input_tokens"] == 1800 + 2700
    assert u["tool_calls"] == 2
    assert (u["repaired_answers"], u["unverified_answers"]) == (1, 1)
    # 6000 input x $2 + 400 output x $10 + 4500 cache reads x $0.10, per million tokens.
    assert u["estimated_cost_usd"] == "0.016450"
    assert u["median_latency_ms"] is not None
    assert u["prices"]["checked_on"] == "2026-12-06"
    raw = r.text
    assert "SECRET" not in raw and "Alex" not in raw and "Called" not in raw
    assert client.get("/chat/usage", params={"since": "2999-01-01"}).json()["turns"] == 0
    assert client.get("/chat/usage", params={"since": "nope"}).status_code == 422


def test_writes_need_x_reviewer(api):
    client, _ = api
    with without_reviewer(client):
        assert client.post("/chat/sessions").status_code == 400
        sid = client.post("/chat/sessions", headers=H).json()["id"]
        assert client.post(f"/chat/sessions/{sid}/messages", json={"content": "hi"}).status_code == 400
    assert client.post("/chat/sessions/999/messages", json={"content": "hi"}, headers=H).status_code == 404
    assert client.get("/chat/sessions/999/messages").status_code == 404


def test_missing_key_gives_user_error(api, monkeypatch):
    """With no usable client the turn still answers, with the user-facing error."""
    from agent import client as chat_client

    def broken(*a, **k):
        raise RuntimeError("ANTHROPIC_API_KEY is not set")

    monkeypatch.setattr(chat_client, "get_chat_client", broken)
    monkeypatch.setattr(config, "CHAT_RETRY_DELAY_SECONDS", 0)
    client, _ = api
    sid = client.post("/chat/sessions", headers=H).json()["id"]
    r = client.post(f"/chat/sessions/{sid}/messages", json={"content": "hi"}, headers=H)
    assert r.status_code == 200
    assert r.json()["content"] == "The assistant could not answer right now. Please try again."
