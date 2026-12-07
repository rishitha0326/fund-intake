"""Part 13 tools (tests 1-7 and more). No network."""
from agent.tools import PAGE_TEXT_LIMIT, SEARCH_LIMIT_CAP, call, run_tool, tool_definitions
from chat_helpers import TODAY, chat_env  # noqa: F401


def test_1_posted_by_default_drafts_only_when_asked(chat_env):
    with chat_env.Session() as db:
        posted = call("query_transactions", db, TODAY, investor_name="Alex Moore")
        drafts = call("query_transactions", db, TODAY, investor_name="Alex Moore", status="draft")
    assert [(r["type"], r["amount"], r["status"]) for r in posted["rows"]] == [("capital_call", "25000.00", "posted")]
    assert posted["totals"] == [{"type": "capital_call", "currency": "USD", "total": "25000.00", "row_count": 1}]
    assert posted["source"] == [{"document_id": chat_env.doc.id, "page": 1}]
    row = posted["rows"][0]
    assert set(row) == {"id", "type", "amount", "currency", "effective_date", "status", "investor_name",
                        "fund_name", "round_number", "document_id", "source_page", "source_quote"}
    assert row["investor_name"] == "Alex Moore" and row["fund_name"] == "Test Fund I"
    assert [(r["type"], r["amount"], r["status"]) for r in drafts["rows"]] == [("fee", "1500.00", "draft")]
    assert "not yet posted" in drafts["note"]


def test_2_ambiguous_investor_returns_candidates(chat_env):
    with chat_env.Session() as db:
        result = call("query_transactions", db, TODAY, investor_name="Pat Kim")
    assert result["error"] == "ambiguous"
    assert result["candidates"] == ["Pat Kim", "Pat Kim Jr."]
    assert "rows" not in result


def test_2b_written_suffix_picks_the_exact_investor(chat_env):
    with chat_env.Session() as db:
        jr = call("query_transactions", db, TODAY, investor_name="pat kim jr")
        plain = call("query_transactions", db, TODAY, investor_name="PAT KIM")
    assert jr["resolved"] == {"investor": "Pat Kim Jr."} and jr["rows"] == []
    assert plain["error"] == "ambiguous"


def test_3_unknown_fund_is_not_found(chat_env):
    with chat_env.Session() as db:
        result = call("query_transactions", db, TODAY, fund_name="Bluewater Opportunity Fund VII")
        summary = call("get_holding_summary", db, TODAY, investor_name="Alex Moore",
                       fund_name="Bluewater Opportunity Fund VII")
    assert result["error"] == "not_found" and result["kind"] == "fund"
    assert summary["error"] == "not_found"


def test_4_limit_100_sets_truncated(chat_env):
    chat_env.add_posted_rows(105, cents=100)
    with chat_env.Session() as db:
        result = call("query_transactions", db, TODAY, investor_name="Pat Kim Jr.")  # holds nothing
        many = call("query_transactions", db, TODAY, fund_name="Test Fund I", type="capital_call")
    assert result["rows"] == [] and result["truncated"] is False
    assert len(many["rows"]) == 100 and many["truncated"] is True
    # The total covers every matching row, not only the 100 returned: 105 x 1.00 + 25000.00.
    assert many["totals"] == [{"type": "capital_call", "currency": "USD", "total": "25105.00", "row_count": 106}]
    assert many["row_count"] == 106


def test_5_search_limit_capped_at_8(chat_env, monkeypatch):
    import agent.tools as tools

    seen = {}

    def fake_search(query, filters, limit, db):
        seen["limit"], seen["posted_only"] = limit, filters.posted_only
        return []

    monkeypatch.setattr(tools, "search_chunks", fake_search)
    with chat_env.Session() as db:
        result = call("search_documents", db, TODAY, query="capital call", limit=50)
    assert seen == {"limit": SEARCH_LIMIT_CAP, "posted_only": False}
    assert result["limit"] == 8 and result["hits"] == []


def test_6_document_page_truncated_at_4000(chat_env):
    with chat_env.Session() as db:
        long_page = call("get_document_page", db, TODAY, document_id=chat_env.doc.id, page_number=2)
        short_page = call("get_document_page", db, TODAY, document_id=chat_env.doc.id, page_number=1)
        missing = call("get_document_page", db, TODAY, document_id=9999, page_number=1)
    assert len(long_page["text"]) == PAGE_TEXT_LIMIT and long_page["truncated"] is True
    assert long_page["char_count"] == 5000
    assert short_page["truncated"] is False and short_page["text"] == "Capital call $25,000.00"
    assert long_page["source"] == [{"document_id": chat_env.doc.id, "page": 2}]
    assert missing["error"] == "not_found"


def test_7_invalid_input_is_an_error_result_not_an_exception(chat_env):
    with chat_env.Session() as db:
        bad_status = run_tool("query_transactions", {"status": "rejected"}, db, TODAY)
        bad_date = run_tool("query_transactions", {"date_from": "last week"}, db, TODAY)
        extra = run_tool("get_document_page", {"document_id": 1, "page_number": 1, "x": 1}, db, TODAY)
        reversed_range = run_tool("query_transactions", {"date_from": "2026-02-01", "date_to": "2026-01-01"}, db, TODAY)
        not_object = run_tool("resolve_date", "last week", db, TODAY)
        unknown = run_tool("delete_everything", {}, db, TODAY)
    for result in (bad_status, bad_date, extra, reversed_range, not_object, unknown):
        assert result["error"] == "invalid_input", result
        assert result["source"] == []
    assert bad_status["detail"][0]["field"] == "status"


def test_holding_summary_totals_and_sources(chat_env):
    with chat_env.Session() as db:
        result = call("get_holding_summary", db, TODAY, investor_name="Alex Moore")
    (h,) = result["holdings"]
    assert (h["commitment"], h["called"], h["fees"], h["unfunded"]) == ("1000000.00", "25000.00", "0.00", "975000.00")
    assert h["latest_statement"] is None
    assert result["source"] == [{"document_id": chat_env.doc.id, "page": 1}]


def test_tool_definitions_have_schemas():
    defs = {d["name"]: d for d in tool_definitions()}
    assert set(defs) == {"query_transactions", "get_holding_summary", "search_documents",
                         "get_document_page", "resolve_date"}
    qt = defs["query_transactions"]["input_schema"]
    assert qt["additionalProperties"] is False
    assert qt["properties"]["status"]["enum"] == ["posted", "draft"]
    assert defs["get_document_page"]["input_schema"]["required"] == ["document_id", "page_number"]
