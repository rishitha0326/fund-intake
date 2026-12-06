"""Dashboard, fund, investor and holding views (Part 10). Read only.

Numbers come from metrics.py (definitions in docs/metrics.md). Amounts are
integer cents inside and strings with 2 decimals here, at the boundary.
"""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import metrics
from database import get_db
from models import SEVERITIES, Alert, Fund, Holding, Investor, Statement, Transaction
from routers.documents import _money

router = APIRouter()


# ---- Serializers ------------------------------------------------------------------------

def _totals(t: metrics.Totals) -> dict:
    return {
        "currency": t.currency,
        "holding_count": t.holding_count,
        "commitment": _money(t.commitment_cents),
        "called": _money(t.called_cents),
        "unfunded": _money(t.unfunded_cents),
        "distributed": _money(t.distributed_cents),
        "fees": _money(t.fees_cents),
        "return_of_capital": _money(t.return_of_capital_cents),
        "over_called_holdings": t.over_called_holdings,
    }


def _by_currency(by_currency: dict[str, metrics.Totals]) -> dict:
    """Totals keyed by currency. currency is the single code, or null when mixed."""
    mixed = len(by_currency) > 1
    return {
        "currency": None if mixed or not by_currency else next(iter(by_currency)),
        "mixed_currency": mixed,
        "by_currency": {c: _totals(t) for c, t in by_currency.items()},
    }


def _holding(h: metrics.HoldingTotals) -> dict:
    return {
        "holding_id": h.holding_id,
        "fund_id": h.fund_id,
        "fund_name": h.fund_name,
        "investor_id": h.investor_id,
        "investor_name": h.investor_name,
        "currency": h.currency,
        "commitment": _money(h.commitment_cents),
        "called": _money(h.called_cents),
        "unfunded": _money(h.unfunded_cents),
        "distributed": _money(h.distributed_cents),
        "fees": _money(h.fees_cents),
        "return_of_capital": _money(h.return_of_capital_cents),
        "over_called": h.over_called,
        "return_of_capital_exceeds_distributed": h.return_of_capital_exceeds_distributed,
    }


def _statement_row(s: metrics.StatementRow | None) -> dict | None:
    if s is None:
        return None
    return {
        "id": s.id,
        "holding_id": s.holding_id,
        "document_id": s.document_id,
        "as_of_date": s.as_of_date,
        "ending_capital": _money(s.ending_capital_cents),
        "contributions_to_date": _money(s.contributions_to_date_cents),
        "distributions_to_date": _money(s.distributions_to_date_cents),
    }


def _variance(v: metrics.Variance) -> dict:
    return {
        "statement_id": v.statement_id,
        "contribution_variance": _money(v.contribution_variance_cents),
        "distribution_variance": _money(v.distribution_variance_cents),
        "has_variance": any(x not in (None, 0) for x in (v.contribution_variance_cents,
                                                         v.distribution_variance_cents)),
    }


def _fund(f: metrics.FundTotals) -> dict:
    return {"fund_id": f.fund_id, "fund_name": f.fund_name, "currency": f.currency, **_totals(f.totals)}


def _get_or_404(db: Session, model, id_: int, label: str):
    obj = db.get(model, id_)
    if obj is None:
        raise HTTPException(404, f"{label} not found")
    return obj


# ---- Endpoints --------------------------------------------------------------------------

@router.get("/dashboard")
def dashboard(as_of: date | None = None, db: Session = Depends(get_db)):
    """Firm totals keyed by currency, per-fund totals, work waiting for review and
    unresolved alerts. Draft and alert counts ignore as_of (they are current work)."""
    firm = metrics.firm_totals(db, as_of)
    alert_rows = db.execute(select(Alert.severity, func.count(Alert.id))
                            .where(Alert.resolved_at.is_(None)).group_by(Alert.severity)).all()
    alerts = {s: 0 for s in SEVERITIES} | dict(alert_rows)
    drafts_t = db.scalar(select(func.count(Transaction.id)).where(Transaction.status == "draft"))
    drafts_s = db.scalar(select(func.count(Statement.id)).where(Statement.status == "draft"))
    posted = metrics.posted_row_count(db, as_of)
    # Part 11: "Last updated" = the latest posted_at of any posted row (ignores as_of).
    last_t = db.scalar(select(func.max(Transaction.posted_at)).where(Transaction.status == "posted"))
    last_s = db.scalar(select(func.max(Statement.posted_at)).where(Statement.status == "posted"))
    return {
        "as_of": as_of,
        "last_posted_at": max((t for t in (last_t, last_s) if t is not None), default=None),
        "empty": posted == 0,  # no posted rows yet (as of the date): show the empty state
        "posted_row_count": posted,
        "firm": _by_currency(firm.by_currency),
        "funds": [_fund(f) for f in firm.funds],
        "pending_review": {
            "draft_transactions": drafts_t,
            "draft_statements": drafts_s,
            "total": drafts_t + drafts_s,
        },
        "unresolved_alerts": alerts,
    }


@router.get("/funds/{fund_id}/summary")
def fund_summary(fund_id: int, as_of: date | None = None, db: Session = Depends(get_db)):
    _get_or_404(db, Fund, fund_id, "Fund")
    f = metrics.fund_totals(db, fund_id, as_of)
    latest = metrics.latest_statements(db, [h.holding_id for h in f.holdings], as_of)
    return {
        "as_of": as_of,
        "fund": _fund(f),
        "holdings": [_holding(h) | {"latest_statement": _statement_row(latest.get(h.holding_id))}
                     for h in f.holdings],
    }


@router.get("/investors/summary")
def investors_summary(as_of: date | None = None, db: Session = Depends(get_db)):
    """Every investor's totals across funds (keyed by currency) and latest statement
    date. Two queries for all investors."""
    holdings = metrics.holdings_totals(db, as_of=as_of)
    latest = metrics.latest_statements(db, as_of=as_of)
    by_investor: dict[int, list[metrics.HoldingTotals]] = {}
    for h in holdings:
        by_investor.setdefault(h.investor_id, []).append(h)
    investors = db.execute(select(Investor.id, Investor.name).order_by(Investor.name)).all()
    out = []
    for inv_id, name in investors:
        hs = by_investor.get(inv_id, [])
        dates = [latest[h.holding_id].as_of_date for h in hs if h.holding_id in latest]
        out.append({"investor_id": inv_id, "investor_name": name, "fund_count": len(hs),
                    "latest_statement_date": max(dates) if dates else None,
                    **_by_currency(metrics.sum_by_currency(hs))})
    return out


@router.get("/investors/{investor_id}/summary")
def investor_summary(investor_id: int, as_of: date | None = None, db: Session = Depends(get_db)):
    inv = _get_or_404(db, Investor, investor_id, "Investor")
    holdings, by_currency = metrics.investor_totals(db, investor_id, as_of)
    latest = metrics.latest_statements(db, [h.holding_id for h in holdings], as_of)
    return {
        "as_of": as_of,
        "investor": {"id": inv.id, "name": inv.name, "account_number": inv.account_number},
        "totals": _by_currency(by_currency),
        "holdings": [
            _holding(h) | {
                "latest_statement": _statement_row(latest.get(h.holding_id)),
                "variance": _variance(metrics.variance(h, latest.get(h.holding_id))),
            }
            for h in holdings
        ],
    }


@router.get("/holdings/{holding_id}/timeline")
def holding_timeline(holding_id: int, db: Session = Depends(get_db)):
    """Posted transactions and posted statements in date order (same date:
    transactions first, then by id). Each item has document_id and page."""
    _get_or_404(db, Holding, holding_id, "Holding")
    txns = db.scalars(select(Transaction).where(Transaction.holding_id == holding_id,
                                                Transaction.status == "posted"))
    stmts = db.scalars(select(Statement).where(Statement.holding_id == holding_id, Statement.status == "posted"))
    items = [
        {"kind": "transaction", "id": t.id, "date": t.effective_date, "type": t.type,
         "amount": _money(t.amount_cents), "document_id": t.document_id, "page": t.source_page or 1,
         "posted_by": t.posted_by}
        for t in txns
    ] + [
        {"kind": "statement", "id": s.id, "date": s.as_of_date, "type": "capital_account_statement",
         "ending_capital": _money(s.ending_capital_cents),
         "contributions_to_date": _money(s.contributions_to_date_cents),
         "distributions_to_date": _money(s.distributions_to_date_cents),
         "document_id": s.document_id, "page": 1, "posted_by": s.posted_by}
        for s in stmts
    ]
    items.sort(key=lambda i: (i["date"], i["kind"] != "transaction", i["id"]))
    return items


@router.get("/holdings/{holding_id}/statements")
def holding_statements(holding_id: int, db: Session = Depends(get_db)):
    """Every posted statement of the holding, newest first (as_of_date, then id)."""
    _get_or_404(db, Holding, holding_id, "Holding")
    rows = db.scalars(select(Statement).where(Statement.holding_id == holding_id, Statement.status == "posted")
                      .order_by(Statement.as_of_date.desc(), Statement.id.desc()))
    return [_statement_row(metrics.StatementRow(s.id, s.holding_id, s.document_id, s.as_of_date,
                                                s.ending_capital_cents, s.contributions_to_date_cents,
                                                s.distributions_to_date_cents)) for s in rows]
