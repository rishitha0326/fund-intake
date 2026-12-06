import { useCallback, useEffect, useState } from 'react'

const TYPES = ['capital_call', 'distribution', 'fee', 'return_of_capital']
const REVIEWER_KEY = 'fundIntake.reviewer'

// Every write sends X-Reviewer (Part 9). Returns {ok, status, body}.
async function call(api, reviewer, method, path, body) {
  const headers = { 'X-Reviewer': reviewer }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const r = await fetch(`${api}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  let data = null
  try {
    data = await r.json()
  } catch {
    data = null
  }
  return { ok: r.ok, status: r.status, body: data }
}

function errorText(res) {
  const d = res.body?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d)) return d.map((e) => e.msg).join('; ')
  return `HTTP ${res.status}`
}

function ReviewerName({ reviewer, setReviewer }) {
  const [draft, setDraft] = useState(reviewer)
  const [editing, setEditing] = useState(!reviewer)
  if (!editing)
    return (
      <p>
        Reviewing as <strong>{reviewer}</strong>{' '}
        <button onClick={() => setEditing(true)}>Change</button>
      </p>
    )
  const save = (e) => {
    e.preventDefault()
    const name = draft.trim()
    if (!name || name.length > 80) return
    localStorage.setItem(REVIEWER_KEY, name)
    setReviewer(name)
    setEditing(false)
  }
  return (
    <form onSubmit={save} className="reviewer-form">
      <label>
        Your name (sent with every approval and edit):{' '}
        <input value={draft} maxLength={80} onChange={(e) => setDraft(e.target.value)} autoFocus />
      </label>{' '}
      <button type="submit" disabled={!draft.trim()}>Save</button>
    </form>
  )
}

function Queue({ queue, selected, onSelect }) {
  if (queue === null) return <p>Loading…</p>
  if (queue.length === 0) return <p>Nothing waiting for review.</p>
  return (
    <ul className="queue">
      {queue.map((d) => (
        <li key={d.id} className={d.id === selected ? 'selected' : ''} onClick={() => onSelect(d.id)}>
          <div className="queue-name">{d.filename}</div>
          <div className="queue-meta">
            {d.doc_type ?? 'unclassified'} · {d.status}
          </div>
          <div>
            {d.unresolved_alert_count > 0 && (
              <span className={`badge ${d.unresolved_error_count > 0 ? 'badge-error' : 'badge-warn'}`}>
                {d.unresolved_alert_count} alert{d.unresolved_alert_count === 1 ? '' : 's'}
              </span>
            )}
            {d.draft_transaction_count + d.draft_statement_count > 0 && (
              <span className="badge">
                {d.draft_transaction_count + d.draft_statement_count} draft
                {d.draft_transaction_count + d.draft_statement_count === 1 ? '' : 's'}
              </span>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}

function holdingLabel(holdings, id) {
  const h = holdings.find((x) => x.id === id)
  return h ? `${h.investor_name} / ${h.fund_name}` : id == null ? '—' : `#${id}`
}

function roundLabel(rounds, id) {
  const r = rounds.find((x) => x.id === id)
  return r ? `${r.round_type} #${r.round_number}` : id == null ? '—' : `#${id}`
}

function TransactionRow({ t, holdings, rounds, onJump, onAction, busy }) {
  const [editing, setEditing] = useState(false)
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const [form, setForm] = useState(null)
  const isDraft = t.status === 'draft'

  const startEdit = (e) => {
    e.stopPropagation()
    setForm({
      amount: t.amount,
      effective_date: t.effective_date,
      type: t.type,
      holding_id: t.holding_id ?? '',
      round_id: t.round_id ?? '',
    })
    setEditing(true)
  }

  const save = async (e) => {
    e.stopPropagation()
    // Send only the fields that changed.
    const changes = {}
    if (form.amount !== t.amount) changes.amount = form.amount.trim()
    if (form.effective_date !== t.effective_date) changes.effective_date = form.effective_date
    if (form.type !== t.type) changes.type = form.type
    const holding = form.holding_id === '' ? null : Number(form.holding_id)
    const round = form.round_id === '' ? null : Number(form.round_id)
    if (holding !== t.holding_id) changes.holding_id = holding
    if (round !== t.round_id) changes.round_id = round
    if (Object.keys(changes).length === 0) return setEditing(false)
    if (await onAction('PATCH', `/transactions/${t.id}`, changes)) setEditing(false)
  }

  const reject = async (e) => {
    e.stopPropagation()
    if (await onAction('POST', `/transactions/${t.id}/reject`, { reason: reason.trim() })) setRejecting(false)
  }

  const fundOf = holdings.find((h) => h.id === (form?.holding_id === '' ? null : Number(form?.holding_id)))?.fund_id
  const stop = (e) => e.stopPropagation()

  return (
    <tr className={`row-${t.status}`} onClick={() => t.source_page && onJump(t.source_page)}
      title={t.source_page ? `Click to show page ${t.source_page}` : ''}>
      <td>
        {editing ? (
          <select value={form.type} onClick={stop} onChange={(e) => setForm({ ...form, type: e.target.value })}>
            {TYPES.map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        ) : t.type}
        <div className="muted">{t.status}{t.posted_by ? ` by ${t.posted_by}` : ''}{t.status === 'rejected' && t.reviewed_by ? ` by ${t.reviewed_by}` : ''}</div>
        {t.rejected_reason && <div className="muted">“{t.rejected_reason}”</div>}
      </td>
      <td className="num">
        {editing ? (
          <input size={12} value={form.amount} onClick={stop} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
        ) : t.amount}
      </td>
      <td>
        {editing ? (
          <input type="date" value={form.effective_date} onClick={stop}
            onChange={(e) => setForm({ ...form, effective_date: e.target.value })} />
        ) : t.effective_date}
      </td>
      <td>
        {editing ? (
          <select value={form.holding_id} onClick={stop} onChange={(e) => setForm({ ...form, holding_id: e.target.value })}>
            <option value="">— none —</option>
            {holdings.map((h) => <option key={h.id} value={h.id}>{h.investor_name} / {h.fund_name}</option>)}
          </select>
        ) : holdingLabel(holdings, t.holding_id)}
      </td>
      <td>
        {editing ? (
          <select value={form.round_id} onClick={stop} onChange={(e) => setForm({ ...form, round_id: e.target.value })}>
            <option value="">— none —</option>
            {rounds.filter((r) => fundOf == null || r.fund_id === fundOf).map((r) => (
              <option key={r.id} value={r.id}>{r.round_type} #{r.round_number} ({r.notice_date})</option>
            ))}
          </select>
        ) : roundLabel(rounds, t.round_id)}
      </td>
      <td className="num">{t.confidence == null ? '—' : t.confidence.toFixed(2)}</td>
      <td className="source">
        {t.source_page ? <a href="#" onClick={(e) => { e.preventDefault(); e.stopPropagation(); onJump(t.source_page) }}>p. {t.source_page}</a> : '—'}
        {t.source_quote && <div className="muted">“{t.source_quote}”</div>}
      </td>
      <td className="actions" onClick={stop}>
        {isDraft && !editing && !rejecting && (
          <>
            <button onClick={startEdit} disabled={busy}>Edit</button>
            <button onClick={() => onAction('POST', `/transactions/${t.id}/approve`)} disabled={busy}>Approve</button>
            <button onClick={() => setRejecting(true)} disabled={busy}>Reject</button>
          </>
        )}
        {editing && (
          <>
            <button onClick={save} disabled={busy}>Save</button>
            <button onClick={() => setEditing(false)}>Cancel</button>
          </>
        )}
        {rejecting && (
          <>
            <input placeholder="Reason" maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
            <button onClick={reject} disabled={busy || !reason.trim()}>Confirm reject</button>
            <button onClick={() => setRejecting(false)}>Cancel</button>
          </>
        )}
      </td>
    </tr>
  )
}

function StatementRow({ s, holdings, onAction, busy }) {
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const reject = async () => {
    if (await onAction('POST', `/statements/${s.id}/reject`, { reason: reason.trim() })) setRejecting(false)
  }
  return (
    <tr className={`row-${s.status}`}>
      <td>{s.as_of_date}<div className="muted">{s.status}{s.posted_by ? ` by ${s.posted_by}` : ''}</div>
        {s.rejected_reason && <div className="muted">“{s.rejected_reason}”</div>}</td>
      <td>{holdingLabel(holdings, s.holding_id)}</td>
      <td className="num">{s.ending_capital}</td>
      <td className="num">{s.contributions_to_date ?? '—'}</td>
      <td className="num">{s.distributions_to_date ?? '—'}</td>
      <td className="actions">
        {s.status === 'draft' && !rejecting && (
          <>
            <button onClick={() => onAction('POST', `/statements/${s.id}/approve`)} disabled={busy}>Approve</button>
            <button onClick={() => setRejecting(true)} disabled={busy}>Reject</button>
          </>
        )}
        {rejecting && (
          <>
            <input placeholder="Reason" maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
            <button onClick={reject} disabled={busy || !reason.trim()}>Confirm reject</button>
            <button onClick={() => setRejecting(false)}>Cancel</button>
          </>
        )}
      </td>
    </tr>
  )
}

export default function Review({ api }) {
  const [reviewer, setReviewer] = useState(() => localStorage.getItem(REVIEWER_KEY) || '')
  const [queue, setQueue] = useState(null)
  const [selected, setSelected] = useState(null)
  const [detail, setDetail] = useState(null)
  const [holdings, setHoldings] = useState([])
  const [rounds, setRounds] = useState([])
  const [page, setPage] = useState(1)
  const [message, setMessage] = useState(null)
  const [busy, setBusy] = useState(false)

  const loadQueue = useCallback(() => {
    fetch(`${api}/review/queue`).then((r) => r.json()).then(setQueue).catch((e) => setMessage({ error: e.message }))
  }, [api])

  const loadDetail = useCallback((id) => {
    if (id == null) return
    fetch(`${api}/documents/${id}/review`).then((r) => r.json()).then(setDetail)
      .catch((e) => setMessage({ error: e.message }))
  }, [api])

  useEffect(() => {
    loadQueue()
    fetch(`${api}/holdings`).then((r) => r.json()).then(setHoldings).catch(() => {})
    fetch(`${api}/rounds`).then((r) => r.json()).then(setRounds).catch(() => {})
  }, [api, loadQueue])

  useEffect(() => { loadDetail(selected) }, [selected, loadDetail])

  const select = (id) => {
    setSelected(id)
    setPage(1)
    setMessage(null)
  }

  // Runs a write, shows the outcome, reloads. Returns true on success.
  const onAction = async (method, path, body) => {
    if (!reviewer) {
      setMessage({ error: 'Enter your name first.' })
      return false
    }
    setBusy(true)
    try {
      const res = await call(api, reviewer, method, path, body)
      if (!res.ok) {
        setMessage({ error: errorText(res) })
        return false
      }
      if (path.endsWith('/approve-all')) {
        const posted = res.body.results.filter((x) => x.status === 'posted').length
        const skipped = res.body.results.filter((x) => x.status === 'skipped')
        setMessage({
          ok: `Posted ${posted} row(s), skipped ${skipped.length}. Document is ${res.body.document_status}.`,
          details: skipped.map((x) => `${x.kind} ${x.id}: ${x.reason}`),
        })
      } else if (res.body?.already_posted) {
        setMessage({ ok: 'Already posted by you; nothing changed.' })
      } else {
        setMessage({ ok: `${method} ${path}: done.` })
      }
      return true
    } catch (e) {
      setMessage({ error: e.message })
      return false
    } finally {
      setBusy(false)
      loadQueue()
      loadDetail(selected)
    }
  }

  const errorAlerts = detail?.alerts.filter((a) => a.severity === 'error') ?? []

  return (
    <div className="review">
      <h1>Review</h1>
      <ReviewerName reviewer={reviewer} setReviewer={setReviewer} />
      {message?.error && <p className="error">{message.error}</p>}
      {message?.ok && (
        <div className="notice">
          {message.ok}
          {message.details?.length > 0 && <ul>{message.details.map((d) => <li key={d}>{d}</li>)}</ul>}
        </div>
      )}
      <div className="review-grid">
        <section className="review-queue">
          <h2>Queue</h2>
          <Queue queue={queue} selected={selected} onSelect={select} />
        </section>

        <section className="review-pdf">
          {detail ? (
            <iframe key={`${detail.id}-${page}`} title="document" src={`${api}/documents/${detail.id}/file#page=${page}`} />
          ) : <p>Select a document.</p>}
        </section>

        <section className="review-drafts">
          {detail && (
            <>
              <h2>{detail.filename}</h2>
              <p className="muted">
                {detail.doc_type ?? 'unclassified'} · {detail.status}
                {detail.pipeline_stop_reason ? ` · stopped: ${detail.pipeline_stop_reason}` : ''}
              </p>

              {detail.alerts.length > 0 && (
                <div className={`banner ${errorAlerts.length ? 'banner-error' : ''}`}>
                  <strong>
                    {detail.alerts.length} unresolved alert{detail.alerts.length === 1 ? '' : 's'}
                    {errorAlerts.length ? ` (${errorAlerts.length} error: blocks approval)` : ''}
                  </strong>
                  <ul>
                    {detail.alerts.map((a) => (
                      <li key={a.id}>
                        [{a.severity}] {a.type}: {a.message}{' '}
                        <a href="#" onClick={(e) => { e.preventDefault(); onAction('POST', `/alerts/${a.id}/resolve`) }}>
                          Resolve
                        </a>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {detail.transactions.length > 0 && (
                <table className="drafts">
                  <thead>
                    <tr>
                      <th>Type</th><th>Amount</th><th>Effective date</th><th>Holding</th><th>Round</th>
                      <th>Confidence</th><th>Source</th><th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.transactions.map((t) => (
                      <TransactionRow key={`${t.id}-${t.updated_at}`} t={t} holdings={holdings} rounds={rounds}
                        onJump={setPage} onAction={onAction} busy={busy} />
                    ))}
                  </tbody>
                </table>
              )}

              {detail.statements.length > 0 && (
                <table className="drafts">
                  <thead>
                    <tr><th>As of</th><th>Holding</th><th>Ending capital</th><th>Contributions</th><th>Distributions</th><th></th></tr>
                  </thead>
                  <tbody>
                    {detail.statements.map((s) => (
                      <StatementRow key={s.id} s={s} holdings={holdings} onAction={onAction} busy={busy} />
                    ))}
                  </tbody>
                </table>
              )}

              {detail.transactions.length === 0 && detail.statements.length === 0 && <p>No draft rows.</p>}

              {detail.draft_transaction_count + detail.draft_statement_count > 0 && (
                <button className="approve-all" disabled={busy}
                  onClick={() => onAction('POST', `/documents/${detail.id}/approve-all`, { resolve_alerts: false })}>
                  Approve all valid
                </button>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  )
}
