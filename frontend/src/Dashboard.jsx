// Part 10: dashboard, clients table, fund and investor pages.
// Every number comes from the API (posted rows only); this file only formats.
import { useEffect, useState } from 'react'

const SERIES_BLUE = '#257de0' // validated single-series color (dataviz palette, light surface)

function money(value, currency) {
  if (value === null || value === undefined) return '—'
  const n = Number(value)
  try {
    return new Intl.NumberFormat(undefined, { style: 'currency', currency: currency || 'USD' }).format(n)
  } catch {
    return `${currency ?? ''} ${n.toFixed(2)}`
  }
}

function useApi(api, path) {
  const [state, setState] = useState({ data: null, error: null })
  useEffect(() => {
    let live = true
    fetch(`${api}${path}`)
      .then(async (r) => (r.ok ? r.json() : Promise.reject(new Error((await r.json()).detail ?? `HTTP ${r.status}`))))
      .then((data) => live && setState({ data, error: null }))
      .catch((e) => live && setState({ data: null, error: String(e.message) }))
    return () => { live = false }
  }, [api, path])
  return state
}

function asOfQuery(asOf) {
  return asOf ? `?as_of=${asOf}` : ''
}

function AsOfPicker({ asOf, setAsOf }) {
  return (
    <div className="asof">
      <label>
        As of{' '}
        <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
      </label>{' '}
      {asOf ? <button onClick={() => setAsOf('')}>Show all dates</button> : <span className="muted">all posted rows</span>}
    </div>
  )
}

function Tile({ label, value, sub, tone, href }) {
  const body = (
    <>
      <div className="tile-label">{label}</div>
      <div className="tile-value">{value}</div>
      <div className="tile-sub">{sub}</div>
    </>
  )
  return href
    ? <a className={`tile ${tone ?? ''}`} href={href}>{body}</a>
    : <div className={`tile ${tone ?? ''}`}>{body}</div>
}

function TotalsTiles({ totals }) {
  const c = totals.currency
  return (
    <>
      <Tile label={`Total commitment${c ? ` (${c})` : ''}`} value={money(totals.commitment, c)} sub="posted only" />
      <Tile label="Called capital" value={money(totals.called, c)} sub="posted only" />
      <Tile
        label="Unfunded commitment"
        value={money(totals.unfunded, c)}
        sub={totals.over_called_holdings ? `posted only · ${totals.over_called_holdings} over-called` : 'posted only'}
      />
      <Tile label="Distributed" value={money(totals.distributed, c)} sub={`posted only · incl. ${money(totals.return_of_capital, c)} return of capital`} />
      <Tile label="Fees" value={money(totals.fees, c)} sub="posted only" />
    </>
  )
}

export function Dashboard({ api }) {
  const [asOf, setAsOf] = useState('')
  const { data, error } = useApi(api, `/dashboard${asOfQuery(asOf)}`)

  return (
    <>
      <h1>Dashboard</h1>
      <AsOfPicker asOf={asOf} setAsOf={setAsOf} />
      {error && <p className="error">Could not load the dashboard: {error}</p>}
      {data && (
        <>
          {data.firm.mixed_currency && (
            <p className="banner">Holdings use more than one currency. Totals are shown per currency and never added together.</p>
          )}
          {Object.values(data.firm.by_currency).map((t) => (
            <div className="tiles" key={t.currency}><TotalsTiles totals={t} /></div>
          ))}
          <div className="tiles">
            <Tile
              label="Pending review"
              value={data.pending_review.total}
              sub={`${data.pending_review.draft_transactions} draft transactions · ${data.pending_review.draft_statements} draft statements · open Review`}
              tone={data.pending_review.total > 0 ? 'tile-warn' : ''}
              href="#/review"
            />
            <Tile
              label="Unresolved alerts"
              value={data.unresolved_alerts.error + data.unresolved_alerts.warning + data.unresolved_alerts.info}
              sub={`${data.unresolved_alerts.error} error · ${data.unresolved_alerts.warning} warning · ${data.unresolved_alerts.info} info`}
            />
          </div>

          {data.empty && (
            <div className="empty">
              <strong>No posted rows{asOf ? ` on or before ${asOf}` : ' yet'}.</strong> Called, distributed and fee totals
              stay at zero until a reviewer approves transactions on the <a href="#/review">Review</a> page.
            </div>
          )}

          <h2>Funds</h2>
          {data.funds.length === 0 ? <p>No funds yet. Run the seed script.</p> : (
            <table>
              <thead>
                <tr>
                  <th>Fund</th><th className="num">Holdings</th><th className="num">Commitment</th>
                  <th className="num">Called</th><th className="num">Unfunded</th><th className="num">Distributed</th><th />
                </tr>
              </thead>
              <tbody>
                {data.funds.map((f) => (
                  <tr key={f.fund_id}>
                    <td>{f.fund_name}</td>
                    <td className="num">{f.holding_count}</td>
                    <td className="num">{money(f.commitment, f.currency)}</td>
                    <td className="num">{money(f.called, f.currency)}</td>
                    <td className={`num ${Number(f.unfunded) < 0 ? 'neg' : ''}`}>{money(f.unfunded, f.currency)}</td>
                    <td className="num">{money(f.distributed, f.currency)}</td>
                    <td><a href={`#/funds/${f.fund_id}`}>Fund page</a></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </>
  )
}

function CurrencyCell({ byCurrency, field }) {
  const entries = Object.values(byCurrency)
  if (entries.length === 0) return <>—</>
  return entries.map((t) => <div key={t.currency}>{money(t[field], t.currency)}</div>)
}

export function InvestorTable({ api }) {
  const { data, error } = useApi(api, '/investors/summary')
  if (error) return <p className="error">Could not load investors: {error}</p>
  if (!data) return <p>Loading…</p>
  if (data.length === 0) return <p>No investors yet. Run the seed script.</p>
  return (
    <table>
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
  )
}

export function FundPage({ api, id }) {
  const [asOf, setAsOf] = useState('')
  const { data, error } = useApi(api, `/funds/${id}/summary${asOfQuery(asOf)}`)
  if (error) return <p className="error">Could not load fund {id}: {error}</p>
  if (!data) return <p>Loading…</p>
  const f = data.fund
  return (
    <>
      <p><a href="#/dashboard">← Dashboard</a></p>
      <h1>{f.fund_name}</h1>
      <AsOfPicker asOf={asOf} setAsOf={setAsOf} />
      <div className="tiles"><TotalsTiles totals={f} /></div>
      <h2>Holdings</h2>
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
              <td className={`num ${h.over_called ? 'neg' : ''}`}>{money(h.unfunded, h.currency)}{h.over_called && ' (over-called)'}</td>
              <td className="num">{money(h.distributed, h.currency)}</td>
              <td className="num">{money(h.fees, h.currency)}</td>
              <td>{h.latest_statement ? h.latest_statement.as_of_date : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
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
            <line x1={m.left} x2={W - m.right} y1={y(tv)} y2={y(tv)} stroke={tv === 0 ? '#c2c2c2' : '#e7e7e7'} strokeWidth="1" />
            <text x={m.left - 8} y={y(tv)} textAnchor="end" dominantBaseline="middle" fontSize="11" fill="#666">{compact(tv)}</text>
          </g>
        ))}
        {points.map((p, i) => (
          <text key={p.id} x={x(t[i])} y={H - m.bottom + 16}
            textAnchor={points.length > 1 && i === points.length - 1 ? 'end' : points.length > 1 && i === 0 ? 'start' : 'middle'} fontSize="11" fill="#666">{p.as_of_date}</text>
        ))}
        <text x={m.left + iw / 2} y={H - 6} textAnchor="middle" fontSize="12" fill="#666">Statement date (as of)</text>
        <text transform={`translate(14 ${m.top + ih / 2}) rotate(-90)`} textAnchor="middle" fontSize="12" fill="#666">
          Ending capital ({currency})
        </text>
        {hover !== null && (
          <line x1={x(t[hover])} x2={x(t[hover])} y1={m.top} y2={m.top + ih} stroke="#c2c2c2" strokeWidth="1" />
        )}
        <path d={path} fill="none" stroke={SERIES_BLUE} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        {points.map((p, i) => (
          <circle key={p.id} cx={x(t[i])} cy={y(v[i])} r={hover === i ? 5 : 4} fill={SERIES_BLUE} stroke="#fff" strokeWidth="2" />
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

function HoldingDetail({ api, holding }) {
  const timeline = useApi(api, `/holdings/${holding.holding_id}/timeline`)
  const statements = useApi(api, `/holdings/${holding.holding_id}/statements`)
  const c = holding.currency
  return (
    <>
      <h2>{holding.fund_name}: ending capital over time</h2>
      {statements.error && <p className="error">{statements.error}</p>}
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
                <td><a href={`${api}/documents/${s.document_id}/file#page=1`} target="_blank" rel="noreferrer">PDF</a></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>{holding.fund_name}: timeline</h2>
      {timeline.error && <p className="error">{timeline.error}</p>}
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
                  <a href={`${api}/documents/${i.document_id}/file#page=${i.page}`} target="_blank" rel="noreferrer">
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

export function InvestorPage({ api, id }) {
  const [asOf, setAsOf] = useState('')
  const [selected, setSelected] = useState(null)
  const { data, error } = useApi(api, `/investors/${id}/summary${asOfQuery(asOf)}`)
  if (error) return <p className="error">Could not load investor {id}: {error}</p>
  if (!data) return <p>Loading…</p>
  const holding = data.holdings.find((h) => h.holding_id === selected) ?? data.holdings[0]
  return (
    <>
      <p><a href="#/clients">← Clients</a></p>
      <h1>{data.investor.name}</h1>
      <p className="muted">Account {data.investor.account_number ?? '—'}</p>
      <AsOfPicker asOf={asOf} setAsOf={setAsOf} />
      {Object.values(data.totals.by_currency).map((t) => (
        <div className="tiles" key={t.currency}><TotalsTiles totals={t} /></div>
      ))}
      <h2>Holdings</h2>
      {data.holdings.length === 0 ? <p>No holdings.</p> : (
        <div className="cards">
          {data.holdings.map((h) => (
            <HoldingCard key={h.holding_id} h={h} selected={holding?.holding_id === h.holding_id}
              onSelect={() => setSelected(h.holding_id)} />
          ))}
        </div>
      )}
      {holding && <HoldingDetail api={api} holding={holding} />}
    </>
  )
}
