"""Ledger aggregates (Part 10). Definitions: docs/metrics.md.

Only posted rows count. Every function runs a fixed number of SQL statements
no matter how many holdings there are: the per-holding sums come from one
grouped query (_holding_rows), latest statements from one window query
(latest_statements), and fund, investor and firm totals are added up in Python
from those rows. No loop issues a query per holding.

Amounts are integer cents. Formatting to strings happens in the API layer.
Holdings carry no currency of their own: a holding's currency is its fund's
commitment_currency, so a fund is always single-currency and only investor
and firm totals can mix currencies (they are keyed by currency, never summed
across currencies).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from models import Fund, Holding, Investor, Statement, Transaction


@dataclass(frozen=True)
class HoldingTotals:
    holding_id: int
    fund_id: int
    fund_name: str
    investor_id: int
    investor_name: str
    currency: str
    commitment_cents: int
    called_cents: int
    distributed_cents: int
    fees_cents: int
    return_of_capital_cents: int

    @property
    def unfunded_cents(self) -> int:
        return self.commitment_cents - self.called_cents

    @property
    def over_called(self) -> bool:
        return self.unfunded_cents < 0

    @property
    def return_of_capital_exceeds_distributed(self) -> bool:
        """Posted return of capital is a component of the gross, so it should never be
        larger. Validation blocks it per document, but edits and resolved alerts can
        let it through. Reported as is and flagged, never clamped."""
        return self.return_of_capital_cents > self.distributed_cents


@dataclass
class Totals:
    """Sums of holding-level values in one currency."""
    currency: str
    holding_count: int = 0
    commitment_cents: int = 0
    called_cents: int = 0
    distributed_cents: int = 0
    fees_cents: int = 0
    return_of_capital_cents: int = 0
    unfunded_cents: int = 0  # sum of holding unfunded (negative holdings included)
    over_called_holdings: int = 0

    def add(self, h: HoldingTotals) -> None:
        assert h.currency == self.currency, "never sum across currencies"
        self.holding_count += 1
        self.commitment_cents += h.commitment_cents
        self.called_cents += h.called_cents
        self.distributed_cents += h.distributed_cents
        self.fees_cents += h.fees_cents
        self.return_of_capital_cents += h.return_of_capital_cents
        self.unfunded_cents += h.unfunded_cents
        self.over_called_holdings += int(h.over_called)


@dataclass(frozen=True)
class StatementRow:
    id: int
    holding_id: int
    document_id: int
    as_of_date: date
    ending_capital_cents: int
    contributions_to_date_cents: int | None
    distributions_to_date_cents: int | None


@dataclass(frozen=True)
class Variance:
    """Latest posted statement minus the posted ledger. None when there is no
    statement or the statement does not state that figure."""
    holding_id: int
    statement_id: int | None
    contribution_variance_cents: int | None
    distribution_variance_cents: int | None


@dataclass
class FundTotals:
    fund_id: int
    fund_name: str
    currency: str
    totals: Totals
    holdings: list[HoldingTotals] = field(default_factory=list)


@dataclass
class FirmTotals:
    by_currency: dict[str, Totals]
    funds: list[FundTotals]

    @property
    def mixed_currency(self) -> bool:
        return len(self.by_currency) > 1


# ---- Queries ----------------------------------------------------------------------------

def _posted_sum(txn_type: str):
    return func.coalesce(func.sum(case((Transaction.type == txn_type, Transaction.amount_cents))), 0)


def _holding_rows(db: Session, *, as_of: date | None = None, fund_id: int | None = None,
                  investor_id: int | None = None, holding_id: int | None = None):
    """One grouped query: every fund (LEFT JOIN, so a fund with no holdings
    still appears with holding_id NULL) with each holding's posted sums."""
    txn_on = and_(Transaction.holding_id == Holding.id, Transaction.status == "posted")
    if as_of is not None:
        txn_on = and_(txn_on, Transaction.effective_date <= as_of)
    q = (
        select(
            Fund.id.label("fund_id"), Fund.name.label("fund_name"), Fund.commitment_currency.label("currency"),
            Holding.id.label("holding_id"), Holding.commitment_cents,
            Investor.id.label("investor_id"), Investor.name.label("investor_name"),
            _posted_sum("capital_call").label("called_cents"),
            _posted_sum("distribution").label("distributed_cents"),
            _posted_sum("fee").label("fees_cents"),
            _posted_sum("return_of_capital").label("return_of_capital_cents"),
        )
        .select_from(Fund)
        .outerjoin(Holding, Holding.fund_id == Fund.id)
        .outerjoin(Investor, Investor.id == Holding.investor_id)
        .outerjoin(Transaction, txn_on)
        .group_by(Fund.id, Holding.id)
        .order_by(Fund.name, Fund.id, Investor.name, Holding.id)
    )
    if fund_id is not None:
        q = q.where(Fund.id == fund_id)
    if investor_id is not None:
        q = q.where(Holding.investor_id == investor_id)
    if holding_id is not None:
        q = q.where(Holding.id == holding_id)
    return db.execute(q).all()


def _to_holding(r) -> HoldingTotals:
    return HoldingTotals(
        holding_id=r.holding_id, fund_id=r.fund_id, fund_name=r.fund_name,
        investor_id=r.investor_id, investor_name=r.investor_name, currency=r.currency,
        commitment_cents=r.commitment_cents, called_cents=r.called_cents,
        distributed_cents=r.distributed_cents, fees_cents=r.fees_cents,
        return_of_capital_cents=r.return_of_capital_cents,
    )


def _group_funds(rows) -> list[FundTotals]:
    funds: dict[int, FundTotals] = {}
    for r in rows:
        ft = funds.get(r.fund_id)
        if ft is None:
            ft = funds[r.fund_id] = FundTotals(r.fund_id, r.fund_name, r.currency, Totals(r.currency))
        if r.holding_id is not None:
            h = _to_holding(r)
            ft.holdings.append(h)
            ft.totals.add(h)
    return list(funds.values())


def sum_by_currency(holdings: list[HoldingTotals], currencies: list[str] = ()) -> dict[str, Totals]:
    out = {c: Totals(c) for c in currencies}
    for h in holdings:
        out.setdefault(h.currency, Totals(h.currency)).add(h)
    return dict(sorted(out.items()))


# ---- Public API -------------------------------------------------------------------------

def holding_totals(db: Session, holding_id: int, as_of: date | None = None) -> HoldingTotals | None:
    rows = [r for r in _holding_rows(db, as_of=as_of, holding_id=holding_id) if r.holding_id is not None]
    return _to_holding(rows[0]) if rows else None


def holdings_totals(db: Session, *, as_of: date | None = None, fund_id: int | None = None,
                    investor_id: int | None = None) -> list[HoldingTotals]:
    """Totals for many holdings in one query."""
    return [_to_holding(r) for r in _holding_rows(db, as_of=as_of, fund_id=fund_id, investor_id=investor_id)
            if r.holding_id is not None]


def latest_statements(db: Session, holding_ids: list[int] | None = None,
                      as_of: date | None = None) -> dict[int, StatementRow]:
    """The posted statement with the greatest as_of_date per holding (ties: greatest
    id), in one window query. holding_ids None means every holding."""
    rank = func.row_number().over(partition_by=Statement.holding_id,
                                  order_by=(Statement.as_of_date.desc(), Statement.id.desc())).label("rn")
    inner = select(Statement.id, Statement.holding_id, Statement.document_id, Statement.as_of_date,
                   Statement.ending_capital_cents, Statement.contributions_to_date_cents,
                   Statement.distributions_to_date_cents, rank).where(
        Statement.status == "posted", Statement.holding_id.is_not(None))
    if as_of is not None:
        inner = inner.where(Statement.as_of_date <= as_of)
    if holding_ids is not None:
        inner = inner.where(Statement.holding_id.in_(holding_ids))
    sub = inner.subquery()
    rows = db.execute(select(sub).where(sub.c.rn == 1)).all()
    return {r.holding_id: StatementRow(r.id, r.holding_id, r.document_id, r.as_of_date, r.ending_capital_cents,
                                       r.contributions_to_date_cents, r.distributions_to_date_cents)
            for r in rows}


def latest_statement(db: Session, holding_id: int, as_of: date | None = None) -> StatementRow | None:
    return latest_statements(db, [holding_id], as_of).get(holding_id)


def variance(totals: HoldingTotals, stmt: StatementRow | None) -> Variance:
    """Statement minus ledger, reported as is (never forced to zero)."""
    def diff(stated: int | None, ledger: int) -> int | None:
        return None if stmt is None or stated is None else stated - ledger

    return Variance(
        holding_id=totals.holding_id,
        statement_id=stmt.id if stmt else None,
        contribution_variance_cents=diff(stmt.contributions_to_date_cents if stmt else None, totals.called_cents),
        distribution_variance_cents=diff(stmt.distributions_to_date_cents if stmt else None,
                                         totals.distributed_cents),
    )


def holding_variance(db: Session, holding_id: int, as_of: date | None = None) -> Variance | None:
    """Latest posted statement vs the posted ledger, both as of the same date
    (default: everything). Two queries."""
    totals = holding_totals(db, holding_id, as_of)
    if totals is None:
        return None
    return variance(totals, latest_statement(db, holding_id, as_of))


def fund_totals(db: Session, fund_id: int, as_of: date | None = None) -> FundTotals | None:
    funds = _group_funds(_holding_rows(db, as_of=as_of, fund_id=fund_id))
    return funds[0] if funds else None


def firm_totals(db: Session, as_of: date | None = None) -> FirmTotals:
    """Every fund's totals and the firm totals keyed by currency. One query."""
    funds = _group_funds(_holding_rows(db, as_of=as_of))
    by_currency = {f.currency: Totals(f.currency) for f in funds}
    for f in funds:
        for h in f.holdings:
            by_currency[f.currency].add(h)
    return FirmTotals(by_currency=dict(sorted(by_currency.items())), funds=funds)


def investor_totals(db: Session, investor_id: int, as_of: date | None = None):
    """(holdings, totals keyed by currency) for one investor. One query."""
    holdings = holdings_totals(db, as_of=as_of, investor_id=investor_id)
    return holdings, sum_by_currency(holdings)


def posted_row_count(db: Session, as_of: date | None = None) -> int:
    """Posted transactions plus posted statements (as of the date). One query."""
    t = select(func.count(Transaction.id)).where(Transaction.status == "posted")
    s = select(func.count(Statement.id)).where(Statement.status == "posted")
    if as_of is not None:
        t = t.where(Transaction.effective_date <= as_of)
        s = s.where(Statement.as_of_date <= as_of)
    return db.execute(select(t.scalar_subquery() + s.scalar_subquery())).scalar_one()
