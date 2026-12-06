"""Part 10 API: dashboard, fund, investor and holding views over TestClient."""
from datetime import date

import metrics
from metrics_helpers import client, ledger, scenario_a, session_factory  # noqa: F401 (fixtures)
from routers.documents import _money


def test_dashboard_matches_metrics_for_scenario_a(ledger, client):
    h = scenario_a(ledger)
    body = client.get("/dashboard").json()
    assert body["empty"] is False
    firm = body["firm"]
    assert (firm["currency"], firm["mixed_currency"]) == ("USD", False)
    usd = firm["by_currency"]["USD"]
    assert usd == {
        "currency": "USD", "holding_count": 1, "commitment": "1000000.00", "called": "400000.00",
        "unfunded": "600000.00", "distributed": "100000.00", "fees": "5000.00",
        "return_of_capital": "20000.00", "over_called_holdings": 0,
    }
    t = metrics.holding_totals(ledger.db, h.id)
    assert (usd["called"], usd["unfunded"], usd["distributed"], usd["fees"]) == (
        _money(t.called_cents), _money(t.unfunded_cents), _money(t.distributed_cents), _money(t.fees_cents))
    [fund] = body["funds"]
    assert (fund["fund_name"], fund["holding_count"], fund["called"]) == ("Scenario A Fund", 1, "400000.00")
    assert body["pending_review"] == {"draft_transactions": 1, "draft_statements": 0, "total": 1}
    assert body["unresolved_alerts"] == {"info": 0, "warning": 0, "error": 0}


def test_dashboard_as_of_changes_totals(ledger, client):
    scenario_a(ledger)
    usd = client.get("/dashboard?as_of=2026-01-31").json()["firm"]["by_currency"]["USD"]
    assert (usd["called"], usd["unfunded"], usd["distributed"], usd["fees"]) == (
        "250000.00", "750000.00", "0.00", "5000.00")
    body = client.get("/dashboard?as_of=2025-12-31").json()
    assert body["empty"] is True and body["as_of"] == "2025-12-31"


def test_dashboard_counts_unresolved_alerts_by_severity(ledger, client):
    from models import Alert

    scenario_a(ledger)
    ledger.db.add_all([Alert(type="x", severity="error", message="m"), Alert(type="y", severity="warning", message="m"),
                       Alert(type="z", severity="warning", message="m")])
    ledger.commit()
    assert client.get("/dashboard").json()["unresolved_alerts"] == {"info": 0, "warning": 2, "error": 1}


def test_invalid_as_of_is_422(ledger, client):
    h = scenario_a(ledger)
    for path in ("/dashboard", f"/funds/{h.fund_id}/summary", f"/investors/{h.investor_id}/summary",
                 "/investors/summary"):
        assert client.get(f"{path}?as_of=2026-13-01").status_code == 422, path
        assert client.get(f"{path}?as_of=yesterday").status_code == 422, path


def test_investor_summary_has_latest_statement_and_variance(ledger, client):
    h = scenario_a(ledger)
    ledger.statement(h, date(2026, 3, 31), 24_000_000, contributions_cents=25_000_000, distributions_cents=0)
    ledger.statement(h, date(2026, 6, 30), 38_000_000, contributions_cents=39_000_000, distributions_cents=10_000_000)
    ledger.statement(h, date(2026, 9, 30), 1, contributions_cents=1, status="draft")
    ledger.commit()
    body = client.get(f"/investors/{h.investor_id}/summary").json()
    assert body["investor"]["name"] == "Scenario A Investor"
    assert body["totals"]["by_currency"]["USD"]["called"] == "400000.00"
    [holding] = body["holdings"]
    assert holding["latest_statement"]["as_of_date"] == "2026-06-30"
    assert holding["latest_statement"]["ending_capital"] == "380000.00"
    assert holding["variance"] == {"statement_id": holding["latest_statement"]["id"],
                                   "contribution_variance": "-10000.00", "distribution_variance": "0.00",
                                   "has_variance": True}
    assert client.get("/investors/9999/summary").status_code == 404


def test_investors_summary_lists_every_investor(ledger, client):
    h = scenario_a(ledger)
    ledger.statement(h, date(2026, 6, 30), 38_000_000, contributions_cents=40_000_000)
    ledger.investor("Zed No Holdings")
    ledger.commit()
    rows = {r["investor_name"]: r for r in client.get("/investors/summary").json()}
    a = rows["Scenario A Investor"]
    assert (a["fund_count"], a["latest_statement_date"]) == (1, "2026-06-30")
    assert a["by_currency"]["USD"]["unfunded"] == "600000.00"
    z = rows["Zed No Holdings"]
    assert (z["fund_count"], z["latest_statement_date"], z["by_currency"]) == (0, None, {})


def test_fund_summary(ledger, client):
    h = scenario_a(ledger)
    body = client.get(f"/funds/{h.fund_id}/summary").json()
    assert body["fund"]["called"] == "400000.00"
    [holding] = body["holdings"]
    assert (holding["investor_name"], holding["unfunded"], holding["over_called"]) == (
        "Scenario A Investor", "600000.00", False)
    assert client.get("/funds/9999/summary").status_code == 404


def test_timeline_in_date_order_with_document_ids(ledger, client):
    h = scenario_a(ledger)
    ledger.statement(h, date(2026, 3, 31), 24_000_000, contributions_cents=25_000_000)
    ledger.statement(h, date(2026, 2, 20), 1_000, status="draft")  # never shown
    ledger.commit()
    items = client.get(f"/holdings/{h.id}/timeline").json()
    assert [(i["date"], i["kind"], i["type"]) for i in items] == [
        ("2026-01-15", "transaction", "capital_call"),
        ("2026-01-15", "transaction", "fee"),
        ("2026-02-20", "transaction", "distribution"),
        ("2026-02-20", "transaction", "return_of_capital"),
        ("2026-03-15", "transaction", "capital_call"),
        ("2026-03-31", "statement", "capital_account_statement"),
    ]
    assert all(isinstance(i["document_id"], int) for i in items)
    assert items[1]["page"] == 2  # the fee row's source page
    assert client.get("/holdings/9999/timeline").status_code == 404


def test_statements_newest_first_without_drafts(ledger, client):
    h = scenario_a(ledger)
    ledger.statement(h, date(2026, 3, 31), 24_000_000, contributions_cents=25_000_000)
    ledger.statement(h, date(2026, 6, 30), 38_000_000, contributions_cents=40_000_000)
    ledger.statement(h, date(2026, 9, 30), 50_000_000, status="draft")
    ledger.statement(h, date(2026, 12, 31), 60_000_000, status="rejected")
    ledger.commit()
    rows = client.get(f"/holdings/{h.id}/statements").json()
    assert [(r["as_of_date"], r["ending_capital"]) for r in rows] == [
        ("2026-06-30", "380000.00"), ("2026-03-31", "240000.00")]
    assert all(isinstance(r["document_id"], int) for r in rows)
    assert client.get("/holdings/9999/statements").status_code == 404


def test_dashboard_last_posted_at_is_latest_posted_row(ledger, client):
    """Part 11: "Last updated" comes from the newest posted_at; drafts never count."""
    from datetime import datetime

    h = scenario_a(ledger)
    assert client.get("/dashboard").json()["last_posted_at"] is None  # helper rows carry no posted_at
    early, late = datetime(2026, 3, 1, 9, 0), datetime(2026, 3, 2, 15, 30)
    ledger.txn(h, "fee", 100, date(2026, 3, 1)).posted_at = early
    s = ledger.statement(h, date(2026, 3, 31), 500_000_00)
    s.posted_at = late
    ledger.txn(h, "fee", 100, date(2026, 3, 1), status="draft").posted_at = datetime(2027, 1, 1)
    ledger.commit()
    assert client.get("/dashboard").json()["last_posted_at"].startswith("2026-03-02T15:30")
