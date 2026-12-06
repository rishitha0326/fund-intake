"""Part 12 search API tests (19-21)."""
from search_helpers import search_env  # noqa: F401  (fixture)

HIT_KEYS = {"chunk_id", "document_id", "filename", "doc_type", "page_number", "snippet", "score",
            "char_start", "char_end", "fund_id", "holding_id"}


def test_19_search_returns_the_expected_shape(search_env):
    r = search_env.client.get("/search", params={"q": "Example National Bank"})
    assert r.status_code == 200
    body = r.json()
    assert body["query"] == '"Example" "National" "Bank"'
    assert len(body["hits"]) == 1
    hit = body["hits"][0]
    assert set(hit) == HIT_KEYS
    assert (hit["document_id"], hit["page_number"]) == (search_env.docs["capital_call_granite"], 2)
    assert hit["fund_id"] == search_env.granite_fund_id and hit["holding_id"] is not None
    assert "[Bank]" in hit["snippet"]
    empty = search_env.client.get("/search", params={"q": "AND ()"})
    assert empty.status_code == 200 and empty.json() == {"query": "", "hits": []}


def test_20_invalid_date_and_unknown_doc_type_are_422(search_env):
    for params in ({"q": "bank", "date_from": "2026-13-01"}, {"q": "bank", "date_to": "yesterday"},
                   {"q": "bank", "doc_type": "invoice"}):
        r = search_env.client.get("/search", params=params)
        assert r.status_code == 422, params
    ok = search_env.client.get("/search", params={"q": "investor", "date_from": "2026-11-01",
                                                  "doc_type": "capital_call"})
    assert ok.status_code == 200 and len(ok.json()["hits"]) == 3


def test_21_document_chunks_lists_only_that_document(search_env):
    doc_id = search_env.docs["capital_call_granite"]
    r = search_env.client.get(f"/documents/{doc_id}/chunks")
    assert r.status_code == 200
    chunks = r.json()
    assert [(c["page_number"], c["chunk_index"]) for c in chunks] == [(1, 0), (2, 0)]
    assert {c["document_id"] for c in chunks} == {doc_id}
    assert "Example National Bank" in chunks[1]["text"]
    assert chunks[0]["header"] == ("Fund: Granite Peak Capital Partners III | Investor: Alder Family Trust | "
                                   "Type: capital_call | Notice: 2026-11-14")
    assert search_env.client.get("/documents/999/chunks").status_code == 404
    assert search_env.client.post("/documents/999/index").status_code == 404
