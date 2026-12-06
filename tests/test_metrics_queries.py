"""Part 10: aggregates run a fixed number of SQL statements, however many
holdings there are (no N+1)."""
from contextlib import contextmanager
from datetime import date

from sqlalchemy import event

import metrics
from metrics_helpers import ledger, session_factory  # noqa: F401 (fixtures)


@contextmanager
def count_statements(engine):
    seen = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", _before)


def _add_holdings(ledger, n: int, start: int):
    fund = ledger.fund(f"Fund {start}")
    for i in range(start, start + n):
        h = ledger.holding(fund, ledger.investor(f"Investor {i}"), 100_000_00)
        ledger.txn(h, "capital_call", 10_000_00, date(2026, 1, 15))
        ledger.txn(h, "distribution", 1_000_00, date(2026, 2, 15))
        ledger.statement(h, date(2026, 3, 31), 9_000_00, contributions_cents=10_000_00)
    ledger.commit()


def _queries(ledger, fn) -> int:
    engine = ledger.db.get_bind()
    ledger.db.expire_all()
    with count_statements(engine) as seen:
        fn()
    return len(seen)


def test_firm_totals_query_count_is_constant(ledger):
    _add_holdings(ledger, 2, 0)
    small = _queries(ledger, lambda: metrics.firm_totals(ledger.db))
    assert metrics.firm_totals(ledger.db).by_currency["USD"].holding_count == 2

    _add_holdings(ledger, 48, 100)
    large = _queries(ledger, lambda: metrics.firm_totals(ledger.db))
    assert metrics.firm_totals(ledger.db).by_currency["USD"].holding_count == 50
    assert small == large == 1


def test_latest_statements_and_investor_views_are_constant(ledger):
    _add_holdings(ledger, 2, 0)
    small = (_queries(ledger, lambda: metrics.latest_statements(ledger.db)),
             _queries(ledger, lambda: metrics.holdings_totals(ledger.db)))
    _add_holdings(ledger, 48, 100)
    large = (_queries(ledger, lambda: metrics.latest_statements(ledger.db)),
             _queries(ledger, lambda: metrics.holdings_totals(ledger.db)))
    assert len(metrics.latest_statements(ledger.db)) == 50
    assert small == large == (1, 1)
