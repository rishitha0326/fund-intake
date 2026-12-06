"""Part 10 metrics, scenarios A-F. Expected values are literals calculated by
hand from the amounts in each scenario (cents), not computed by metrics.py."""
from datetime import date

import metrics
from metrics_helpers import client, ledger, scenario_a, session_factory  # noqa: F401 (fixtures)


# ---- Scenario A: one holding ---------------------------------------------------------

def test_scenario_a_holding_totals(ledger):
    h = scenario_a(ledger)
    t = metrics.holding_totals(ledger.db, h.id)
    # called = 250,000 + 150,000 (draft 200,000 and rejected 50,000 excluded)
    assert t.called_cents == 40_000_000
    assert t.commitment_cents == 100_000_000
    assert t.unfunded_cents == 60_000_000  # 1,000,000 - 400,000
    assert t.distributed_cents == 10_000_000  # gross only; ROC not added again
    assert t.fees_cents == 500_000
    assert t.return_of_capital_cents == 2_000_000
    assert t.over_called is False
    assert t.return_of_capital_exceeds_distributed is False


def test_scenario_a_fund_and_firm_totals_equal_the_single_holding(ledger):
    h = scenario_a(ledger)
    f = metrics.fund_totals(ledger.db, h.fund_id)
    assert (f.totals.holding_count, f.totals.called_cents, f.totals.unfunded_cents,
            f.totals.distributed_cents, f.totals.fees_cents, f.totals.return_of_capital_cents) == (
        1, 40_000_000, 60_000_000, 10_000_000, 500_000, 2_000_000)
    firm = metrics.firm_totals(ledger.db)
    assert firm.mixed_currency is False
    usd = firm.by_currency["USD"]
    assert (usd.commitment_cents, usd.called_cents, usd.unfunded_cents) == (100_000_000, 40_000_000, 60_000_000)


def test_unknown_holding_and_fund_return_none(ledger):
    assert metrics.holding_totals(ledger.db, 999) is None
    assert metrics.fund_totals(ledger.db, 999) is None
    assert metrics.holding_variance(ledger.db, 999) is None


# ---- Scenario B: over-called ---------------------------------------------------------

def test_scenario_b_over_called(ledger):
    fund, inv = ledger.fund("B Fund"), ledger.investor("B Investor")
    h = ledger.holding(fund, inv, 10_000_000)  # 100,000.00
    ledger.txn(h, "capital_call", 7_000_000, date(2026, 1, 15))  # 70,000
    ledger.txn(h, "capital_call", 5_000_000, date(2026, 2, 15))  # 50,000 -> 120,000 total
    ledger.commit()
    t = metrics.holding_totals(ledger.db, h.id)
    assert t.called_cents == 12_000_000
    assert t.unfunded_cents == -2_000_000  # -20,000.00
    assert t.over_called is True
    f = metrics.fund_totals(ledger.db, fund.id)
    assert (f.totals.unfunded_cents, f.totals.over_called_holdings) == (-2_000_000, 1)


# ---- Scenario C: statements ----------------------------------------------------------

def _statements(ledger, h, june_contributions=40_000_000):
    ledger.statement(h, date(2026, 3, 31), 24_000_000, contributions_cents=25_000_000, distributions_cents=0)
    ledger.statement(h, date(2026, 6, 30), 38_000_000, contributions_cents=june_contributions,
                     distributions_cents=10_000_000)
    ledger.statement(h, date(2026, 9, 30), 50_000_000, contributions_cents=60_000_000, status="draft")
    ledger.commit()


def test_scenario_c_latest_statement_ignores_drafts(ledger):
    h = scenario_a(ledger)
    _statements(ledger, h)
    s = metrics.latest_statement(ledger.db, h.id)
    assert s.as_of_date == date(2026, 6, 30)
    assert s.ending_capital_cents == 38_000_000


def test_scenario_c_variance_zero_against_scenario_a(ledger):
    h = scenario_a(ledger)
    _statements(ledger, h)
    v = metrics.holding_variance(ledger.db, h.id)
    assert v.contribution_variance_cents == 0  # 400,000 - 400,000
    assert v.distribution_variance_cents == 0  # 100,000 - 100,000


def test_scenario_c_variance_reported_as_is(ledger):
    h = scenario_a(ledger)
    _statements(ledger, h, june_contributions=39_000_000)
    v = metrics.holding_variance(ledger.db, h.id)
    assert v.contribution_variance_cents == -1_000_000  # 390,000 - 400,000 = -10,000.00


def test_scenario_c_latest_statement_as_of_and_none(ledger):
    h = scenario_a(ledger)
    assert metrics.latest_statement(ledger.db, h.id) is None
    assert metrics.holding_variance(ledger.db, h.id).contribution_variance_cents is None
    _statements(ledger, h)
    assert metrics.latest_statement(ledger.db, h.id, as_of=date(2026, 5, 31)).as_of_date == date(2026, 3, 31)
    assert metrics.latest_statement(ledger.db, h.id, as_of=date(2026, 3, 30)) is None
    # as of 2026-03-31 the ledger has 400,000 called (both calls on or before) and the
    # March statement says 250,000: variance -150,000.00
    v = metrics.holding_variance(ledger.db, h.id, as_of=date(2026, 3, 31))
    assert v.contribution_variance_cents == -15_000_000


def test_latest_statement_batch_is_per_holding(ledger):
    fund, a, b = ledger.fund(), ledger.investor("A"), ledger.investor("B")
    ha, hb = ledger.holding(fund, a, 1), ledger.holding(fund, b, 1)
    ledger.statement(ha, date(2026, 3, 31), 100)
    ledger.statement(ha, date(2026, 6, 30), 200)
    ledger.statement(hb, date(2026, 3, 31), 300)
    ledger.commit()
    latest = metrics.latest_statements(ledger.db)
    assert {k: v.ending_capital_cents for k, v in latest.items()} == {ha.id: 200, hb.id: 300}


# ---- Scenario D: as_of ---------------------------------------------------------------

def test_scenario_d_as_of_january(ledger):
    h = scenario_a(ledger)
    t = metrics.holding_totals(ledger.db, h.id, as_of=date(2026, 1, 31))
    # On or before 2026-01-31: the 250,000 call and its 5,000 fee only.
    assert t.called_cents == 25_000_000
    assert t.fees_cents == 500_000
    assert t.distributed_cents == 0
    assert t.return_of_capital_cents == 0
    assert t.unfunded_cents == 75_000_000  # 1,000,000 - 250,000


def test_scenario_d_as_of_february_and_boundary(ledger):
    h = scenario_a(ledger)
    t = metrics.holding_totals(ledger.db, h.id, as_of=date(2026, 2, 20))  # distribution day itself counts
    assert (t.called_cents, t.distributed_cents, t.return_of_capital_cents) == (25_000_000, 10_000_000, 2_000_000)
    t = metrics.holding_totals(ledger.db, h.id, as_of=date(2026, 1, 14))
    assert (t.called_cents, t.fees_cents, t.unfunded_cents) == (0, 0, 100_000_000)


# ---- Scenario E: multiple currencies ---------------------------------------------------

def test_scenario_e_mixed_currency(ledger):
    usd, eur = ledger.fund("Dollar Fund", "USD"), ledger.fund("Euro Fund", "EUR")
    inv = ledger.investor()
    hu = ledger.holding(usd, inv, 100_000_000)  # 1,000,000.00 USD
    he = ledger.holding(eur, inv, 50_000_000)  # 500,000.00 EUR
    ledger.txn(hu, "capital_call", 40_000_000, date(2026, 1, 15))  # 400,000.00 USD
    ledger.txn(he, "capital_call", 10_000_000, date(2026, 1, 15))  # 100,000.00 EUR
    ledger.commit()

    firm = metrics.firm_totals(ledger.db)
    assert firm.mixed_currency is True
    assert list(firm.by_currency) == ["EUR", "USD"]
    assert (firm.by_currency["USD"].commitment_cents, firm.by_currency["USD"].called_cents,
            firm.by_currency["USD"].unfunded_cents) == (100_000_000, 40_000_000, 60_000_000)
    assert (firm.by_currency["EUR"].commitment_cents, firm.by_currency["EUR"].called_cents,
            firm.by_currency["EUR"].unfunded_cents) == (50_000_000, 10_000_000, 40_000_000)

    f = metrics.fund_totals(ledger.db, usd.id)  # single-currency fund: unchanged
    assert (f.currency, f.totals.commitment_cents, f.totals.called_cents, f.totals.unfunded_cents) == (
        "USD", 100_000_000, 40_000_000, 60_000_000)

    _, by_currency = metrics.investor_totals(ledger.db, inv.id)
    assert {c: t.called_cents for c, t in by_currency.items()} == {"EUR": 10_000_000, "USD": 40_000_000}


def test_scenario_e_api_keys_totals_by_currency(ledger, client):
    usd, eur = ledger.fund("Dollar Fund", "USD"), ledger.fund("Euro Fund", "EUR")
    inv = ledger.investor()
    ledger.txn(ledger.holding(usd, inv, 100_000_000), "capital_call", 40_000_000, date(2026, 1, 15))
    ledger.txn(ledger.holding(eur, inv, 50_000_000), "capital_call", 10_000_000, date(2026, 1, 15))
    ledger.commit()
    firm = client.get("/dashboard").json()["firm"]
    assert firm["mixed_currency"] is True and firm["currency"] is None
    assert firm["by_currency"]["USD"]["called"] == "400000.00"
    assert firm["by_currency"]["EUR"]["called"] == "100000.00"
    totals = client.get(f"/investors/{inv.id}/summary").json()["totals"]
    assert totals["mixed_currency"] is True
    assert set(totals["by_currency"]) == {"EUR", "USD"}


# ---- Scenario F: empty ---------------------------------------------------------------

def test_scenario_f_no_posted_rows(ledger, client):
    fund, inv = ledger.fund("Empty Fund"), ledger.investor()
    h = ledger.holding(fund, inv, 30_000_000)  # 300,000.00
    ledger.fund("Fund Without Holdings")
    ledger.txn(h, "capital_call", 1_000_000, date(2026, 1, 15), status="draft")
    ledger.statement(h, date(2026, 3, 31), 500, status="draft")
    ledger.commit()

    t = metrics.holding_totals(ledger.db, h.id)
    assert (t.called_cents, t.distributed_cents, t.fees_cents, t.return_of_capital_cents) == (0, 0, 0, 0)
    assert t.unfunded_cents == 30_000_000  # all of the commitment
    assert metrics.latest_statement(ledger.db, h.id) is None

    body = client.get("/dashboard").json()
    assert body["empty"] is True
    assert body["posted_row_count"] == 0
    usd = body["firm"]["by_currency"]["USD"]
    assert [usd[k] for k in ("called", "distributed", "fees", "return_of_capital")] == ["0.00"] * 4
    no_holdings = next(f for f in body["funds"] if f["fund_name"] == "Fund Without Holdings")
    assert [no_holdings[k] for k in ("commitment", "called", "unfunded", "distributed", "fees",
                                     "return_of_capital")] == ["0.00"] * 6
    assert body["pending_review"] == {"draft_transactions": 1, "draft_statements": 1, "total": 2}

    holding = client.get(f"/investors/{inv.id}/summary").json()["holdings"][0]
    assert holding["latest_statement"] is None
    assert holding["variance"]["contribution_variance"] is None


def test_completely_empty_database(client):
    body = client.get("/dashboard").json()
    assert body["empty"] is True
    assert body["funds"] == []
    assert body["firm"] == {"currency": None, "mixed_currency": False, "by_currency": {}}


# ---- Return of capital larger than the gross ----------------------------------------------

def test_return_of_capital_exceeding_distributions_is_flagged_not_clamped(ledger):
    fund, inv = ledger.fund(), ledger.investor()
    h = ledger.holding(fund, inv, 100_000_000)
    ledger.txn(h, "distribution", 1_000_000, date(2026, 2, 1))  # 10,000.00
    ledger.txn(h, "return_of_capital", 1_500_000, date(2026, 2, 1))  # 15,000.00
    ledger.commit()
    t = metrics.holding_totals(ledger.db, h.id)
    assert (t.distributed_cents, t.return_of_capital_cents) == (1_000_000, 1_500_000)
    assert t.return_of_capital_exceeds_distributed is True
