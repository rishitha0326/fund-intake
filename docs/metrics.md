# Metrics (Part 10)

Implemented in `backend/metrics.py`, served by `backend/routers/dashboard.py`, tested in
`tests/test_metrics.py`, `tests/test_dashboard_api.py` and `tests/test_metrics_queries.py`.

## Rules for every number

- **Only posted rows count.** Draft and rejected transactions and statements never enter a total.
- All amounts are integer cents internally. They become strings with 2 decimals (`"125000.00"`,
  negatives as `"-20000.00"`) only at the API boundary.
- **as_of** (optional, `YYYY-MM-DD`): when set, only posted transactions with
  `effective_date <= as_of` and posted statements with `as_of_date <= as_of` count. Without it,
  everything posted counts. An invalid date is a 422.
- A holding's currency is its fund's `commitment_currency` (holdings have no currency column).
  Amounts are never summed across currencies.

## Holding-level definitions

| Metric | Definition |
|---|---|
| Commitment | `holdings.commitment_cents`. |
| Called capital | Sum of posted `capital_call` transactions. |
| Distributed | Sum of posted `distribution` transactions. These are gross amounts. `return_of_capital` rows are part of the gross distribution and are **not** added again. |
| Fees | Sum of posted `fee` transactions. Shown separately; not included in called capital or distributed. |
| Return of capital | Sum of posted `return_of_capital` transactions. A component of distributions, never a separate total. |
| Unfunded commitment | Commitment minus called capital. A negative result is reported as negative, and `over_called` is `true`. |
| Latest statement | The posted statement with the greatest `as_of_date`; ties go to the greatest `id`. Older statements stay visible as their own dated records (`GET /holdings/{id}/statements`). |
| Contribution variance | Latest statement `contributions_to_date` minus called capital. Reported as is, never forced to zero. `null` when there is no statement or it does not state contributions. |
| Distribution variance | Latest statement `distributions_to_date` minus distributed. Same rules. |

The variance compares the statement and the ledger as of the same date: with `as_of`, both the
statement and the transactions are limited to that date.

### Return of capital larger than the gross distribution

Return of capital is a component of the gross, so posted return of capital should never exceed
posted distributions. Validation (`return_of_capital_exceeds_gross`, error) blocks it per document,
but a reviewer can resolve the alert or edit rows before approving. Metrics report both sums as
they are and set `return_of_capital_exceeds_distributed: true` on the holding. Nothing is clamped
or subtracted.

## Fund and firm totals

- **Fund totals** are sums of the fund's holding-level values (commitment, called, distributed,
  fees, return of capital, unfunded), plus `holding_count` and `over_called_holdings`. Unfunded is
  the sum of holding unfunded values, so an over-called holding reduces it. A fund is always one
  currency.
- **Firm totals** are the sums across all funds, **keyed by currency**. When funds use more than one
  currency, `mixed_currency` is `true` and `currency` is `null`; each currency has its own totals.
  Investor totals across funds follow the same rule.

## Query shape

Each aggregate runs a fixed number of SQL statements, whatever the number of holdings: one grouped
query for every holding's posted sums (`funds LEFT JOIN holdings LEFT JOIN transactions ... GROUP BY`),
one window query (`ROW_NUMBER() OVER (PARTITION BY holding_id ORDER BY as_of_date DESC, id DESC)`)
for latest statements. Fund, investor and firm totals are added up in Python from those rows.
`tests/test_metrics_queries.py` checks that the count does not grow from 2 to 50 holdings. The index
`ix_transactions_holding_id_type_status` (migration da81e3d0e7e7) supports the sums.
