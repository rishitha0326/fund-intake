"""Scripted fake Claude client for the Part 13 chat tests. No network.

    client = ScriptedChatClient([tool_use(("query_transactions", {...})), text("... [doc:1 p.1]")])

Each script item is a response dict, a callable(params) -> response dict, or an
exception instance to raise. Every call's params are kept (deep-copied) in
client.calls. A call past the end of the script fails the test.
"""
from __future__ import annotations

import copy
import itertools

_ids = itertools.count(1)
USAGE = {"input_tokens": 1200, "output_tokens": 80, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 900}


def text(answer: str, usage: dict | None = None, stop_reason: str = "end_turn") -> dict:
    return {"id": f"msg_fake_{next(_ids)}", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "stop_reason": stop_reason, "usage": dict(usage or USAGE),
            "content": [{"type": "text", "text": answer}]}


def tool_use(*calls: tuple[str, dict], usage: dict | None = None) -> dict:
    return {"id": f"msg_fake_{next(_ids)}", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "stop_reason": "tool_use", "usage": dict(usage or USAGE),
            "content": [{"type": "thinking", "thinking": "", "signature": "sig"}] + [
                {"type": "tool_use", "id": f"toolu_fake_{next(_ids)}", "name": name, "input": inp}
                for name, inp in calls]}


class ScriptedChatClient:
    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls: list[dict] = []

    def create_message(self, **params):
        self.calls.append(copy.deepcopy(params))
        if not self.script:
            raise AssertionError("ScriptedChatClient: no scripted response left")
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item(params) if callable(item) else item


class ForeverToolClient(ScriptedChatClient):
    """Asks for a tool on every call."""

    def create_message(self, **params):
        self.calls.append(copy.deepcopy(params))
        return tool_use(("resolve_date", {"expression": "last week"}))


class SearchAndCiteChatClient:
    """Fake model for the E2E chat UI tests (Part 14): no network, real tools.

    First call: asks for search_documents("capital"). Next call: answers from the
    tool result, citing the first source page it returned ([doc:ID p.N]), with no
    amounts, so the real grounding check passes. With no source it says so. A
    repair call (tool_choice none) answers without citations.
    """

    QUERY = "capital"

    def __init__(self):
        self.calls = 0

    def create_message(self, **params):
        import json

        self.calls += 1
        messages = params.get("messages") or []
        last = messages[-1] if messages else {}
        content = last.get("content")
        results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"] \
            if isinstance(content, list) else []
        if (params.get("tool_choice") or {}).get("type") == "none":
            return text("I could not verify a source for that question.")
        if not results:
            return tool_use(("search_documents", {"query": self.QUERY}))
        try:
            payload = json.loads(results[0].get("content") or "{}")
        except (TypeError, ValueError):
            payload = {}
        sources = payload.get("source") or []
        if not sources:
            return text("I could not find a matching document in the records.")
        first = sources[0]
        return text(f"The capital call notice is on page {first['page']} of document {first['document_id']} "
                    f"[doc:{first['document_id']} p.{first['page']}].\n"
                    f"- Found by searching documents for \"{self.QUERY}\".")
