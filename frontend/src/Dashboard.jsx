// Part 10: dashboard, clients table, fund and investor pages. Part 11: shared
// API client, as-of from the top bar, loading/empty/error states, "Last
// updated", and colors from CSS variables so light and dark mode both read.
// Every number comes from the API (posted rows only); this file only formats.
import { useState } from 'react'
import { fileUrl, money, useApi, utcDate } from './api.js'
import { Async, Empty, ErrorState, Loading } from './ui.jsx'

function asOfQuery(asOf) {
  return asOf ? `?as_of=${asOf}` : ''
}

// A stat tile. A warning tone always comes with an icon and words, never color alone.
function Tile({ label, value, sub, tone, href, testid, warnText }) {
  const body = (
    <>
      <div className="tile-label">{label}</div>
      <div className="tile-value" data-testid={testid ? `${testid}-value` : undefined}>{value}</div>
      <div className="tile-sub">
        {warnText && <span className="warn-text"><span aria-hidden="true">⚠</span> {warnText} · </span>}
        {sub}
      </div>
    </>
  )
  const cls = `tile ${tone ?? ''}`
  return href
    ? <a className={cls} href={href} data-testid={testid}>{body}</a>
    : <div className={cls} data-testid={testid}>{body}</div>
}

function TotalsTiles({ totals }) {
  const c = totals.currency
  const over = totals.over_called_holdings
  return (
    <>
      <Tile testid="tile-commitment" label={`Total commitment${c ? ` (${c})` : ''}`} value={money(totals.commitment, c)} sub="posted only" />
      <Tile testid="tile-called" label="Called capital" value={money(totals.called, c)} sub="posted only" />
      <Tile testid="tile-unfunded" label="Unfunded commitment" value={money(totals.unfunded, c)}
        tone={over ? 'tile-warn' : ''} warnText={over ? `${over} over-called` : null} sub="posted only" />
      <Tile testid="tile-distributed" label="Distributed" value={money(totals.distributed, c)}
        sub={`posted only · incl. ${money(totals.return_of_capital, c)} return of capital`} />
      <Tile testid="tile-fees" label="Fees" value={money(totals.fees, c)} sub="posted only" />
    </>
  )
}

export function Dashboard({ asOf }) {
  const q = useApi(`/dashboard${asOfQuery(asOf)}`)
  return (
    <>
      <div className="page-head">
        <h1>Dashboard</h1>
        {q.data && (
          <span className="muted" data-testid="last-updated">
            Last updated {q.data.last_posted_at ? utcDate(q.data.last_posted_at).toLocaleString() : 'never (nothing posted yet)'}
          </span>
        )}
      </div>
      <Async q={q} what="the dashboard">
        {(data) => (
          <>
            {data.empty && (
              <Empty testid="dashboard-empty">
                <strong>No posted transactions{asOf ? ` on or before ${asOf}` : ' yet'}.</strong>{' '}
                {asOf
                  ? 'Pick a later date or clear the as-of filter.'
                  : <>Upload a capital call, distribution, or statement on the <a href="#/upload">Upload</a> page, then approve its rows on the <a href="#/review">Review</a> page.</>}
              </Empty>
            )}
            {data.firm.mixed_currency && (
              <p className="banner"><span aria-hidden="true">ℹ</span> Holdings use more than one currency. Totals are shown per currency and never added together.</p>
            )}
            {Object.values(data.firm.by_currency).map((t) => (
              <div className="tiles" key={t.currency} data-testid={`tiles-${t.currency}`}><TotalsTiles totals={t} /></div>
            ))}
            <div className="tiles">
              <Tile testid="tile-pending" label="Pending review" value={data.pending_review.total}
                sub={`${data.pending_review.draft_transactions} draft transactions · ${data.pending_review.draft_statements} draft statements · open Review`}
                tone={data.pending_review.total > 0 ? 'tile-warn' : ''}
                warnText={data.pending_review.total > 0 ? 'waiting' : null} href="#/review" />
              <Tile testid="tile-alerts" label="Unresolved alerts"
                value={data.unresolved_alerts.error + data.unresolved_alerts.warning + data.unresolved_alerts.info}
                tone={data.unresolved_alerts.error > 0 ? 'tile-warn' : ''}
                warnText={data.unresolved_alerts.error > 0 ? `${data.unresolved_alerts.error} error` : null}
                sub={`${data.unresolved_alerts.error} error · ${data.unresolved_alerts.warning} warning · ${data.unresolved_alerts.info} info · open Alerts`}
                href="#/alerts" />
            </div>

            <h2>Funds</h2>
            {data.funds.length === 0 ? <Empty>No funds yet. Run the seed script (cd backend &amp;&amp; python seed.py).</Empty> : (
              <table data-testid="fund-table">
                <thead>
                  <tr>
                    <th>Fund</th><th className="num">Holdings</th><th className="num">Commitment</th>
                    <th className="num">Called</th><th className="num">Unfunded</th><th className="num">Distributed</th><th />
                  </tr>
                </thead>
                <tbody>
                  {data.funds.map((f) => (
                    <tr key={f.fund_id} data-testid="fund-row">
                      <td>{f.fund_name}</td>
                      <td className="num">{f.holding_count}</td>
                      <td className="num">{money(f.commitment, f.currency)}</td>
                      <td className="num">{money(f.called, f.currency)}</td>
                      <td className={`num ${Number(f.unfunded) < 0 ? 'neg' : ''}`}>
                        {money(f.unfunded, f.currency)}{Number(f.unfunded) < 0 && <> <span aria-hidden="true">⚠</span> over-called</>}
                      </td>
                      <td className="num">{money(f.distributed, f.currency)}</td>
                      <td><a href={`#/funds/${f.fund_id}`}>Fund page</a></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </Async>
    </>
  )
}

function CurrencyCell({ byCurrency, field }) {
  const entries = Object.values(byCurrency)
  if (entries.length === 0) return <>—</>
  return entries.map((t) => <div key={t.currency}>{money(t[field], t.currency)}</div>)
}

export function InvestorTable() {
  const q = useApi('/investors/summary')
  return (
    <Async q={q} what="investors" empty="No investors yet. Run the seed script (cd backend && python seed.py).">
      {(data) => (
        <table data-testid="investor-table">
          <thead>
            <tr>
              <th>Investor</th><th className="num">Funds</th><th className="num">Commitment</th><th className="num">Called</th>
              <th className="num">Unfunded</th><th className="num">Distributed</th><th>Latest statement</th>
            </tr>
          </thead>
          <tbody>
            {data.map((i) => (
              <tr key={i.investor_id}>
                <td><a href={`#/investors/${i.investor_id}`}>{i.investor_name}</a></td>
                <td className="num">{i.fund_count}</td>
                {['commitment', 'called', 'unfunded', 'distributed'].map((f) => (
                  <td className="num" key={f}><CurrencyCell byCurrency={i.by_currency} field={f} /></td>
                ))}
                <td>{i.latest_statement_date ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Async>
  )
}

export function FundPage({ id, asOf }) {
  const q = useApi(`/funds/${id}/summary${asOfQuery(asOf)}`)
  return (
    <>
      <p><a href="#/funds">← Funds</a></p>
      <Async q={q} what={`fund ${id}`}>
        {(data) => {
          const f = data.fund
          return (
            <>
              <h1>{f.fund_name}</h1>
              <div className="tiles"><TotalsTiles totals={f} /></div>
              <h2>Holdings</h2>
              {data.holdings.length === 0 ? <Empty>No holdings in this fund yet.</Empty> : (
                <table>
                  <thead>
                    <tr>
                      <th>Investor</th><th className="num">Commitment</th><th className="num">Called</th><th className="num">Unfunded</th>
                      <th className="num">Distributed</th><th className="num">Fees</th><th>Latest statement</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.holdings.map((h) => (
                      <tr key={h.holding_id}>
                        <td><a href={`#/investors/${h.investor_id}`}>{h.investor_name}</a></td>
                        <td className="num">{money(h.commitment, h.currency)}</td>
                        <td className="num">{money(h.called, h.currency)}</td>
                        <td className={`num ${h.over_called ? 'neg' : ''}`}>{money(h.unfunded, h.currency)}{h.over_called && <> <span aria-hidden="true">⚠</span> over-called</>}</td>
                        <td className="num">{money(h.distributed, h.currency)}</td>
                        <td className="num">{money(h.fees, h.currency)}</td>
                        <td>{h.latest_statement ? h.latest_statement.as_of_date : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          )
        }}
      </Async>
    </>
  )
}

function VarianceBadge({ variance, currency }) {
  if (!variance.has_variance) return null
  const parts = []
  if (variance.contribution_variance && Number(variance.contribution_variance) !== 0)
    parts.push(`contributions ${money(variance.contribution_variance, currency)}`)
  if (variance.distribution_variance && Number(variance.distribution_variance) !== 0)
    parts.push(`distributions ${money(variance.distribution_variance, currency)}`)
  return (
    <span className="badge badge-warn" title="Latest statement minus the posted ledger">
      ⚠ Variance vs ledger: {parts.join(', ')}
    </span>
  )
}

function HoldingCard({ h, selected, onSelect }) {
  const s = h.latest_statement
  return (
    <div className={`card ${selected ? 'card-selected' : ''}`} onClick={onSelect}>
      <div className="card-title">{h.fund_name}</div>
      <dl>
        <dt>Called</dt><dd>{money(h.called, h.currency)}</dd>
        <dt>Unfunded</dt><dd className={h.over_called ? 'neg' : ''}>{money(h.unfunded, h.currency)}{h.over_called && ' (over-called)'}</dd>
        <dt>Distributed</dt><dd>{money(h.distributed, h.currency)}</dd>
        <dt>Ending capital</dt>
        <dd>{s ? <>{money(s.ending_capital, h.currency)} <span className="muted">({s.as_of_date})</span></> : <span className="muted">no posted statement</span>}</dd>
      </dl>
      <VarianceBadge variance={h.variance} currency={h.currency} />
      {h.return_of_capital_exceeds_distributed && (
        <span className="badge badge-error">⚠ Return of capital exceeds distributions</span>
      )}
    </div>
  )
}

// One line, labeled axes, hairline grid, crosshair + tooltip on hover.
function EndingCapitalChart({ statements, currency }) {
  const [hover, setHover] = useState(null)
  const points = [...statements].sort((a, b) => a.as_of_date.localeCompare(b.as_of_date))
  if (points.length === 0) return <p className="muted">No posted statements for this holding yet.</p>

  const W = 640, H = 260, m = { top: 16, right: 44, bottom: 44, left: 88 }
  const iw = W - m.left - m.right, ih = H - m.top - m.bottom
  const t = points.map((p) => Date.parse(`${p.as_of_date}T00:00:00Z`))
  const v = points.map((p) => Number(p.ending_capital))
  const t0 = Math.min(...t), t1 = Math.max(...t)
  // Round ticks: 4 steps of 1, 2, 2.5 or 5 x 10^k that cover the largest value.
  const raw = Math.max(...v, 0) / 4 || 1
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((st) => st >= raw)
  const vmax = step * 4
  const x = (ti) => (t1 === t0 ? m.left + iw / 2 : m.left + ((ti - t0) / (t1 - t0)) * iw)
  const y = (vi) => m.top + ih - (vi / vmax) * ih
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * vmax)
  const compact = (n) => new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 }).format(n)
  const path = points.map((_, i) => `${i ? 'L' : 'M'}${x(t[i]).toFixed(1)},${y(v[i]).toFixed(1)}`).join(' ')

  const onMove = (e) => {
    const rect = e.currentTarget.getBoundingClientRect()
    const px = ((e.clientX - rect.left) / rect.width) * W
    let best = 0
    t.forEach((ti, i) => { if (Math.abs(x(ti) - px) < Math.abs(x(t[best]) - px)) best = i })
    setHover(best)
  }

  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Ending capital over time, ${points.length} statements`}
        onPointerMove={onMove} onPointerLeave={() => setHover(null)}>
        {ticks.map((tv) => (
          <g key={tv}>
            <line x1={m.left} x2={W - m.right} y1={y(tv)} y2={y(tv)} className={tv === 0 ? 'chart-axis' : 'chart-grid'} strokeWidth="1" />
            <text x={m.left - 8} y={y(tv)} textAnchor="end" dominantBaseline="middle" fontSize="11" className="chart-ink">{compact(tv)}</text>
          </g>
        ))}
        {points.map((p, i) => (
          <text key={p.id} x={x(t[i])} y={H - m.bottom + 16}
            textAnchor={points.length > 1 && i === points.length - 1 ? 'end' : points.length > 1 && i === 0 ? 'start' : 'middle'} fontSize="11" className="chart-ink">{p.as_of_date}</text>
        ))}
        <text x={m.left + iw / 2} y={H - 6} textAnchor="middle" fontSize="12" className="chart-ink">Statement date (as of)</text>
        <text transform={`translate(14 ${m.top + ih / 2}) rotate(-90)`} textAnchor="middle" fontSize="12" className="chart-ink">
          Ending capital ({currency})
        </text>
        {hover !== null && (
          <line x1={x(t[hover])} x2={x(t[hover])} y1={m.top} y2={m.top + ih} className="chart-axis" strokeWidth="1" />
        )}
        <path d={path} fill="none" className="chart-line" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        {points.map((p, i) => (
          <circle key={p.id} cx={x(t[i])} cy={y(v[i])} r={hover === i ? 5 : 4} className="chart-dot" strokeWidth="2" />
        ))}
      </svg>
      {hover !== null && (
        <div className="chart-tip" style={{ left: `${(x(t[hover]) / W) * 100}%` }}>
          <strong>{money(points[hover].ending_capital, currency)}</strong>
          <div className="muted">{points[hover].as_of_date}</div>
        </div>
      )}
    </div>
  )
}

const TYPE_LABELS = {
  capital_call: 'Capital call', distribution: 'Distribution', fee: 'Fee',
  return_of_capital: 'Return of capital (part of distribution)', capital_account_statement: 'Statement',
}

function HoldingDetail({ holding }) {
  const timeline = useApi(`/holdings/${holding.holding_id}/timeline`)
  const statements = useApi(`/holdings/${holding.holding_id}/statements`)
  const c = holding.currency
  return (
    <>
      <h2>{holding.fund_name}: ending capital over time</h2>
      {statements.error && <ErrorState message={statements.error} onRetry={statements.reload} />}
      {!statements.data && !statements.error && <Loading what="statements" />}
      {statements.data && <EndingCapitalChart statements={statements.data} currency={c} />}
      {statements.data && statements.data.length > 0 && (
        <table className="compact">
          <thead><tr><th>As of</th><th className="num">Ending capital</th><th className="num">Contributions to date</th><th className="num">Distributions to date</th><th /></tr></thead>
          <tbody>
            {statements.data.map((s) => (
              <tr key={s.id}>
                <td>{s.as_of_date}</td>
                <td className="num">{money(s.ending_capital, c)}</td>
                <td className="num">{money(s.contributions_to_date, c)}</td>
                <td className="num">{money(s.distributions_to_date, c)}</td>
                <td><a href={fileUrl(s.document_id, 1)} target="_blank" rel="noreferrer">PDF</a></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>{holding.fund_name}: timeline</h2>
      {timeline.error && <ErrorState message={timeline.error} onRetry={timeline.reload} />}
      {!timeline.data && !timeline.error && <Loading what="the timeline" />}
      {timeline.data && timeline.data.length === 0 && <p className="muted">Nothing posted for this holding yet.</p>}
      {timeline.data && timeline.data.length > 0 && (
        <table className="compact">
          <thead><tr><th>Date</th><th>Entry</th><th className="num">Amount</th><th>Source</th></tr></thead>
          <tbody>
            {timeline.data.map((i) => (
              <tr key={`${i.kind}-${i.id}`}>
                <td>{i.date}</td>
                <td>{TYPE_LABELS[i.type] ?? i.type}</td>
                <td className="num">{i.kind === 'statement' ? <>ending {money(i.ending_capital, c)}</> : money(i.amount, c)}</td>
                <td>
                  <a href={fileUrl(i.document_id, i.page)} target="_blank" rel="noreferrer">
                    Document {i.document_id}, page {i.page}
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

export function InvestorPage({ id, asOf }) {
  const [selected, setSelected] = useState(null)
  const q = useApi(`/investors/${id}/summary${asOfQuery(asOf)}`)
  if (q.error) return <ErrorState message={q.error} onRetry={q.reload} />
  if (!q.data) return <Loading what={`investor ${id}`} />
  const data = q.data
  const holding = data.holdings.find((h) => h.holding_id === selected) ?? data.holdings[0]
  return (
    <>
      <p><a href="#/clients">← Clients</a></p>
      <h1>{data.investor.name}</h1>
      <p className="muted">Account {data.investor.account_number ?? '—'}</p>
      {Object.values(data.totals.by_currency).map((t) => (
        <div className="tiles" key={t.currency}><TotalsTiles totals={t} /></div>
      ))}
      <h2>Holdings</h2>
      {data.holdings.length === 0 ? <Empty>This investor has no holdings yet.</Empty> : (
        <div className="cards">
          {data.holdings.map((h) => (
            <HoldingCard key={h.holding_id} h={h} selected={holding?.holding_id === h.holding_id}
              onSelect={() => setSelected(h.holding_id)} />
          ))}
        </div>
      )}
      {holding && <HoldingDetail holding={holding} />}
    </>
  )
}
