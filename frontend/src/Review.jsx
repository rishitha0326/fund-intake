// Part 9 review screen, polished in Part 11: sorted document list with counts,
// keyboard approve (a) and reject (r) on the selected draft, a confirmation
// before "Approve all valid", plain-words errors, and auto-advance to the next
// document once the current one has no drafts left.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  alertLabel, docTypeLabel, fileUrl, get, money, notifyChanged, request, useOnChanged, useReviewer,
} from './api.js'
import { Empty, ErrorState, Loading, StatusBadge } from './ui.jsx'

const TYPES = ['capital_call', 'distribution', 'fee', 'return_of_capital']
const TYPE_LABELS = { capital_call: 'Capital call', distribution: 'Distribution', fee: 'Fee', return_of_capital: 'Return of capital' }

// Needing attention first: open errors, then any alert, then drafts; newest within a group.
export function sortQueue(queue) {
  const rank = (d) => (d.unresolved_error_count > 0 ? 0 : d.unresolved_alert_count > 0 ? 1
    : d.draft_transaction_count + d.draft_statement_count > 0 ? 2 : 3)
  return [...queue].sort((a, b) => rank(a) - rank(b) || b.id - a.id)
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`
}

function Queue({ queue, error, retry, selected, onSelect }) {
  if (error) return <ErrorState message={error} onRetry={retry} />
  if (queue === null) return <Loading what="the review queue" />
  if (queue.length === 0)
    return <Empty>Nothing waiting for review. <a href="#/upload">Upload</a> a notice or statement to start.</Empty>
  return (
    <ul className="queue" data-testid="review-queue">
      {queue.map((d) => {
        const drafts = d.draft_transaction_count + d.draft_statement_count
        return (
          <li key={d.id} className={d.id === selected ? 'selected' : ''} data-testid="queue-item" data-doc-id={d.id}
            data-filename={d.filename} onClick={() => onSelect(d.id)} aria-selected={d.id === selected}>
            <div className="queue-name">{d.filename}</div>
            <div className="queue-meta">{docTypeLabel(d.doc_type)} <StatusBadge status={d.status} /></div>
            <div>
              <span className="badge" data-testid="queue-drafts">{plural(drafts, 'draft')}</span>
              {d.unresolved_alert_count > 0 && (
                <span className={`badge ${d.unresolved_error_count > 0 ? 'badge-error' : 'badge-warn'}`} data-testid="queue-alerts">
                  ⚠ {plural(d.unresolved_alert_count, 'alert')}
                </span>
              )}
            </div>
          </li>
        )
      })}
    </ul>
  )
}

function holdingLabel(holdings, id) {
  const h = holdings.find((x) => x.id === id)
  return h ? `${h.investor_name} / ${h.fund_name}` : id == null ? 'Not assigned' : `#${id}`
}

function roundLabel(rounds, id) {
  const r = rounds.find((x) => x.id === id)
  return r ? `${r.round_type} #${r.round_number}` : id == null ? '—' : `#${id}`
}

function currencyOf(holdings, id) {
  return holdings.find((h) => h.id === id)?.currency ?? 'USD'
}

function RejectForm({ onConfirm, onCancel, busy }) {
  const [reason, setReason] = useState('')
  const ref = useRef(null)
  useEffect(() => { ref.current?.focus() }, [])
  const submit = (e) => {
    e.preventDefault()
    if (reason.trim()) onConfirm(reason.trim())
  }
  return (
    <form onSubmit={submit} onClick={(e) => e.stopPropagation()}>
      <input ref={ref} data-testid="reject-reason" placeholder="Reason (required)" maxLength={300} value={reason}
        onChange={(e) => setReason(e.target.value)} onKeyDown={(e) => { if (e.key === 'Escape') onCancel() }} />
      <button type="submit" data-testid="reject-confirm" disabled={busy || !reason.trim()}>Confirm reject</button>
      <button type="button" onClick={onCancel}>Cancel</button>
    </form>
  )
}

function TransactionRow({ t, holdings, rounds, selected, onSelect, rejecting, setRejecting, act, busy }) {
  const [editing, setEditing] = useState(false)
  const [form, setForm] = useState(null)
  const isDraft = t.status === 'draft'

  const startEdit = (e) => {
    e.stopPropagation()
    setForm({ amount: t.amount, effective_date: t.effective_date, type: t.type,
      holding_id: t.holding_id ?? '', round_id: t.round_id ?? '' })
    setEditing(true)
  }

  const save = async (e) => {
    e.stopPropagation()
    const changes = {}
    if (form.amount !== t.amount) changes.amount = form.amount.trim()
    if (form.effective_date !== t.effective_date) changes.effective_date = form.effective_date
    if (form.type !== t.type) changes.type = form.type
    const holding = form.holding_id === '' ? null : Number(form.holding_id)
    const round = form.round_id === '' ? null : Number(form.round_id)
    if (holding !== t.holding_id) changes.holding_id = holding
    if (round !== t.round_id) changes.round_id = round
    if (Object.keys(changes).length === 0) return setEditing(false)
    if (await act('edit', t, changes)) setEditing(false)
  }

  const fundOf = holdings.find((h) => h.id === (form?.holding_id === '' ? null : Number(form?.holding_id)))?.fund_id
  const stop = (e) => e.stopPropagation()

  return (
    <tr className={`row-${t.status} ${selected ? 'row-selected' : ''}`} onClick={() => onSelect(t)}
      data-testid="txn-row" data-id={t.id} data-type={t.type} data-status={t.status} aria-selected={selected}
      title={t.source_page ? `Selected rows jump to page ${t.source_page}` : ''}>
      <td>
        {editing ? (
          <select value={form.type} onClick={stop} onChange={(e) => setForm({ ...form, type: e.target.value })}>
            {TYPES.map((x) => <option key={x} value={x}>{TYPE_LABELS[x]}</option>)}
          </select>
        ) : TYPE_LABELS[t.type] ?? t.type}
        <div>
          <StatusBadge status={t.status} testid="txn-status" />
          <span className="muted">{t.posted_by ? ` by ${t.posted_by}` : ''}{t.status === 'rejected' && t.reviewed_by ? ` by ${t.reviewed_by}` : ''}</span>
        </div>
        {t.rejected_reason && <div className="muted">“{t.rejected_reason}”</div>}
      </td>
      <td className="num" data-testid="txn-amount">
        {editing ? (
          <input size={12} value={form.amount} onClick={stop} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
        ) : money(t.amount, currencyOf(holdings, t.holding_id))}
      </td>
      <td>
        {editing ? (
          <input type="date" value={form.effective_date} onClick={stop} onChange={(e) => setForm({ ...form, effective_date: e.target.value })} />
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
        {t.source_page ? `p. ${t.source_page}` : '—'}
        {t.source_quote && <div className="muted">“{t.source_quote}”</div>}
      </td>
      <td className="actions" onClick={stop}>
        {isDraft && !editing && !rejecting && (
          <>
            <button onClick={startEdit} disabled={busy} data-testid="edit-btn">Edit</button>
            <button onClick={() => act('approve', t)} disabled={busy} data-testid="approve-btn">Approve</button>
            <button onClick={() => setRejecting(true)} disabled={busy} data-testid="reject-btn">Reject</button>
          </>
        )}
        {editing && (
          <>
            <button onClick={save} disabled={busy} data-testid="save-btn">Save</button>
            <button onClick={() => setEditing(false)}>Cancel</button>
          </>
        )}
        {rejecting && <RejectForm busy={busy} onCancel={() => setRejecting(false)} onConfirm={(r) => act('reject', t, { reason: r })} />}
      </td>
    </tr>
  )
}

function StatementRow({ s, holdings, selected, onSelect, rejecting, setRejecting, act, busy }) {
  const c = currencyOf(holdings, s.holding_id)
  return (
    <tr className={`row-${s.status} ${selected ? 'row-selected' : ''}`} onClick={() => onSelect(s)}
      data-testid="stmt-row" data-id={s.id} data-status={s.status} aria-selected={selected}>
      <td>{s.as_of_date}<div><StatusBadge status={s.status} testid="stmt-status" />
        <span className="muted">{s.posted_by ? ` by ${s.posted_by}` : ''}</span></div>
        {s.rejected_reason && <div className="muted">“{s.rejected_reason}”</div>}</td>
      <td>{holdingLabel(holdings, s.holding_id)}</td>
      <td className="num">{money(s.ending_capital, c)}</td>
      <td className="num">{money(s.contributions_to_date, c)}</td>
      <td className="num">{money(s.distributions_to_date, c)}</td>
      <td className="actions" onClick={(e) => e.stopPropagation()}>
        {s.status === 'draft' && !rejecting && (
          <>
            <button onClick={() => act('approve', s)} disabled={busy} data-testid="approve-btn">Approve</button>
            <button onClick={() => setRejecting(true)} disabled={busy} data-testid="reject-btn">Reject</button>
          </>
        )}
        {rejecting && <RejectForm busy={busy} onCancel={() => setRejecting(false)} onConfirm={(r) => act('reject', s, { reason: r })} />}
      </td>
    </tr>
  )
}

// What approve-all would post, using the server's rules: nothing while an error
// alert is open; otherwise every draft with a holding.
export function approveAllPreview(detail, holdings) {
  const errorOpen = detail.alerts.some((a) => a.severity === 'error')
  const drafts = [...detail.transactions.filter((t) => t.status === 'draft'),
    ...detail.statements.filter((s) => s.status === 'draft')]
  const willPost = errorOpen ? [] : drafts.filter((r) => r.holding_id != null)
  const totals = {}
  for (const t of detail.transactions) {
    if (!willPost.includes(t)) continue
    const c = currencyOf(holdings, t.holding_id)
    totals[c] = (totals[c] ?? 0) + t.amount_cents
  }
  return {
    errorOpen,
    draftCount: drafts.length,
    rows: willPost.length,
    statements: willPost.filter((r) => r.as_of_date !== undefined).length,
    totals: Object.entries(totals).map(([currency, cents]) => ({ currency, amount: cents / 100 })),
  }
}

function ApproveAllConfirm({ preview, onConfirm, onCancel, busy }) {
  return (
    <div className="confirm" role="dialog" aria-label="Confirm approve all" data-testid="approve-all-confirm">
      {preview.rows === 0 ? (
        <p data-testid="approve-all-summary">
          No rows can post: {preview.errorOpen ? 'resolve the error alerts first.' : 'assign a holding to each row first.'}
        </p>
      ) : (
        <p data-testid="approve-all-summary">
          Post <strong>{plural(preview.rows, 'row')}</strong>
          {preview.statements > 0 && ` (including ${plural(preview.statements, 'statement')})`}
          {preview.totals.length > 0 && <> totaling {preview.totals.map((t) => <strong key={t.currency}>{money(t.amount, t.currency)} </strong>)}</>}
          {preview.rows < preview.draftCount && ` · ${preview.draftCount - preview.rows} will be skipped`}.
          Posted rows cannot be edited.
        </p>
      )}
      <button onClick={onConfirm} disabled={busy || preview.rows === 0} data-testid="approve-all-yes">Post {plural(preview.rows, 'row')}</button>{' '}
      <button onClick={onCancel} data-testid="approve-all-cancel">Cancel</button>
    </div>
  )
}

const isTyping = (el) => el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))

export default function Review({ docId, navigate }) {
  const reviewer = useReviewer()
  const [queue, setQueue] = useState(null)
  const [queueError, setQueueError] = useState(null)
  const [detail, setDetail] = useState(null)
  const [detailError, setDetailError] = useState(null)
  const [holdings, setHoldings] = useState([])
  const [rounds, setRounds] = useState([])
  const [page, setPage] = useState(1)
  const [message, setMessage] = useState(null)
  const [busy, setBusy] = useState(false)
  const [sel, setSel] = useState(null) // {kind: 'transaction'|'statement', id}
  const [rejecting, setRejecting] = useState(null) // same shape
  const [confirming, setConfirming] = useState(false)
  const selected = docId == null ? null : Number(docId)

  const loadQueue = useCallback(async () => {
    try {
      const q = sortQueue(await get('/review/queue'))
      setQueue(q)
      setQueueError(null)
      return q
    } catch (e) {
      setQueueError(e.message)
      return null
    }
  }, [])

  const loadDetail = useCallback(async (id) => {
    if (id == null) { setDetail(null); return null }
    try {
      const d = await get(`/documents/${id}/review`)
      setDetail(d)
      setDetailError(null)
      return d
    } catch (e) {
      setDetailError(e.message)
      return null
    }
  }, [])

  const loadRefs = useCallback(() => {
    get('/holdings').then(setHoldings).catch(() => {})
    get('/rounds').then(setRounds).catch(() => {})
  }, [])

  useEffect(() => { loadQueue(); loadRefs() }, [loadQueue, loadRefs])
  useOnChanged(loadQueue)

  // Pick the first document when none is in the URL.
  useEffect(() => {
    if (selected == null && queue && queue.length > 0) navigate(`#/review/${queue[0].id}`, true)
  }, [selected, queue, navigate])

  useEffect(() => {
    setPage(1); setSel(null); setRejecting(null); setConfirming(false)
    loadDetail(selected)
  }, [selected, loadDetail])

  const rows = useMemo(() => detail ? [
    ...detail.transactions.map((t) => ({ kind: 'transaction', row: t })),
    ...detail.statements.map((s) => ({ kind: 'statement', row: s })),
  ] : [], [detail])

  const selectRow = (kind, row) => {
    setSel({ kind, id: row.id })
    if (row.source_page) setPage(row.source_page)
  }

  const isSel = (kind, id) => sel?.kind === kind && sel?.id === id

  // After a write: reload; move to the next draft in this document, or to the
  // next document in the queue once this one has no drafts left.
  const afterWrite = async (kind, row) => {
    const [q, d] = await Promise.all([loadQueue(), loadDetail(selected)])
    notifyChanged()
    if (!d) return
    const left = d.draft_transaction_count + d.draft_statement_count
    if (left === 0) {
      const next = q?.find((x) => x.id !== selected)
      if (next) {
        setMessage((m) => ({ ...m, ok: `${m?.ok ?? 'Done.'} ${d.filename} is fully reviewed; moved to the next document.` }))
        navigate(`#/review/${next.id}`)
      } else {
        setMessage((m) => ({ ...m, ok: `${m?.ok ?? 'Done.'} Everything in the queue is reviewed.` }))
      }
      return
    }
    const all = [...d.transactions.map((t) => ['transaction', t]), ...d.statements.map((s) => ['statement', s])]
    const at = all.findIndex(([k, r]) => k === kind && r.id === row.id)
    const nextDraft = [...all.slice(at + 1), ...all.slice(0, at + 1)].find(([, r]) => r.status === 'draft')
    if (nextDraft) setSel({ kind: nextDraft[0], id: nextDraft[1].id })
  }

  const kindOf = (row) => (row.as_of_date !== undefined && row.ending_capital !== undefined ? 'statement' : 'transaction')

  // One path for buttons and keys, so both get the same server checks.
  const act = async (action, row, payload) => {
    if (!reviewer) {
      setMessage({ error: 'Enter your name in the top bar first. It is recorded with every approval.' })
      return false
    }
    const kind = kindOf(row)
    const base = kind === 'statement' ? `/statements/${row.id}` : `/transactions/${row.id}`
    const label = kind === 'statement' ? 'statement' : (TYPE_LABELS[row.type] ?? row.type).toLowerCase()
    setBusy(true)
    try {
      if (action === 'approve') {
        const res = await request('POST', `${base}/approve`)
        setMessage({ ok: res?.already_posted ? `This ${label} row was already posted by you. Nothing changed.` : `Posted the ${label} row.` })
      } else if (action === 'reject') {
        await request('POST', `${base}/reject`, { body: payload })
        setMessage({ ok: `Rejected the ${label} row. It will not count toward any totals.` })
        setRejecting(null)
      } else {
        await request('PATCH', base, { body: payload })
        setMessage({ ok: `Saved changes to the ${label} row.` })
      }
      await afterWrite(kind, row)
      return true
    } catch (e) {
      const verb = { approve: 'approve', reject: 'reject', edit: 'save' }[action]
      setMessage({ error: `Could not ${verb} this ${label} row. ${e.detail ? `${e.detail}.` : e.message}` })
      await Promise.all([loadQueue(), loadDetail(selected)])
      return false
    } finally {
      setBusy(false)
    }
  }

  const approveAll = async () => {
    if (!reviewer) {
      setMessage({ error: 'Enter your name in the top bar first. It is recorded with every approval.' })
      return
    }
    setBusy(true)
    try {
      const res = await request('POST', `/documents/${detail.id}/approve-all`, { body: { resolve_alerts: false } })
      const posted = res.results.filter((x) => x.status === 'posted').length
      const skipped = res.results.filter((x) => x.status === 'skipped')
      setMessage({ ok: `Posted ${plural(posted, 'row')}${skipped.length ? `, skipped ${skipped.length}` : ''}.`,
        details: skipped.map((x) => `${x.kind} ${x.id}: ${x.reason}`) })
      setConfirming(false)
      await afterWrite('transaction', { id: -1 })
    } catch (e) {
      setMessage({ error: `Could not approve all. ${e.detail || e.message}` })
    } finally {
      setBusy(false)
    }
  }

  const resolveAlert = async (a) => {
    if (!reviewer) {
      setMessage({ error: 'Enter your name in the top bar first. It is recorded when you resolve an alert.' })
      return
    }
    try {
      await request('POST', `/alerts/${a.id}/resolve`)
      setMessage({ ok: `Resolved: ${alertLabel(a.type)}.` })
    } catch (e) {
      setMessage({ error: `Could not resolve the alert. ${e.detail || e.message}` })
    }
    await Promise.all([loadQueue(), loadDetail(selected)])
    notifyChanged()
  }

  // Keyboard: a = approve, r = reject the selected row; j/k or arrows move the selection.
  const keyState = useRef({})
  keyState.current = { rows, sel, busy, act, selectRow }
  useEffect(() => {
    const onKey = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(document.activeElement)) return
      const { rows: rs, sel: s, busy: b, act: doAct, selectRow: pick } = keyState.current
      const i = rs.findIndex((x) => s && x.kind === s.kind && x.row.id === s.id)
      if (e.key === 'ArrowDown' || e.key === 'j' || e.key === 'ArrowUp' || e.key === 'k') {
        if (rs.length === 0) return
        const step = e.key === 'ArrowDown' || e.key === 'j' ? 1 : -1
        const next = rs[i < 0 ? 0 : (i + step + rs.length) % rs.length]
        pick(next.kind, next.row)
        e.preventDefault()
        return
      }
      if (i < 0 || b) return
      if (e.key === 'a') { e.preventDefault(); doAct('approve', rs[i].row) }
      if (e.key === 'r' && rs[i].row.status === 'draft') { e.preventDefault(); setRejecting({ kind: rs[i].kind, id: rs[i].row.id }) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const errorAlerts = detail?.alerts.filter((a) => a.severity === 'error') ?? []
  const preview = detail ? approveAllPreview(detail, holdings) : null

  return (
    <div className="review">
      <h1>Review</h1>
      {!reviewer && <p className="banner" data-testid="reviewer-needed">⚠ Enter your name in the top bar to approve, reject or resolve.</p>}
      {message?.error && <p className="banner banner-error" role="alert" data-testid="review-error">✕ {message.error}</p>}
      {message?.ok && (
        <div className="notice" role="status" data-testid="review-message">
          ✓ {message.ok}
          {message.details?.length > 0 && <ul>{message.details.map((d) => <li key={d}>{d}</li>)}</ul>}
        </div>
      )}
      <div className="review-grid">
        <section className="review-queue">
          <h2>Documents</h2>
          <Queue queue={queue} error={queueError} retry={loadQueue} selected={selected}
            onSelect={(id) => { setMessage(null); navigate(`#/review/${id}`) }} />
        </section>

        <section className="review-pdf">
          {detail ? (
            <iframe key={`${detail.id}-${page}`} title="document" data-testid="pdf-frame" src={fileUrl(detail.id, page)} />
          ) : queue && queue.length > 0 && !detailError ? <Loading what="the document" /> : null}
        </section>

        <section className="review-drafts">
          {detailError && <ErrorState message={detailError} onRetry={() => loadDetail(selected)} />}
          {detail && (
            <>
              <h2 data-testid="review-title">{detail.filename}</h2>
              <p className="muted">
                {docTypeLabel(detail.doc_type)} · <StatusBadge status={detail.status} testid="review-doc-status" />
                {detail.pipeline_stop_reason ? ` · stopped: ${detail.pipeline_stop_reason}` : ''}
              </p>

              {detail.alerts.length > 0 && (
                <div className={`banner ${errorAlerts.length ? 'banner-error' : ''}`} data-testid="review-alerts">
                  <strong>
                    ⚠ {plural(detail.alerts.length, 'unresolved alert')}
                    {errorAlerts.length ? ` (${errorAlerts.length} error: blocks approval)` : ''}
                  </strong>
                  <ul>
                    {detail.alerts.map((a) => (
                      <li key={a.id}>
                        <strong>{a.severity === 'error' ? 'Error' : a.severity === 'warning' ? 'Warning' : 'Info'}:</strong>{' '}
                        {alertLabel(a.type)}. {a.message}{' '}
                        <button className="link" onClick={() => resolveAlert(a)} data-testid="review-resolve-alert">Resolve</button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {detail.transactions.length > 0 && (
                <table className="drafts" data-testid="txn-table">
                  <thead>
                    <tr><th>Type</th><th className="num">Amount</th><th>Effective date</th><th>Holding</th><th>Round</th>
                      <th className="num">Confidence</th><th>Source</th><th /></tr>
                  </thead>
                  <tbody>
                    {detail.transactions.map((t) => (
                      <TransactionRow key={`${t.id}-${t.updated_at}`} t={t} holdings={holdings} rounds={rounds}
                        selected={isSel('transaction', t.id)} onSelect={(r) => selectRow('transaction', r)}
                        rejecting={rejecting?.kind === 'transaction' && rejecting.id === t.id}
                        setRejecting={(on) => setRejecting(on ? { kind: 'transaction', id: t.id } : null)}
                        act={act} busy={busy} />
                    ))}
                  </tbody>
                </table>
              )}

              {detail.statements.length > 0 && (
                <table className="drafts" data-testid="stmt-table">
                  <thead>
                    <tr><th>As of</th><th>Holding</th><th className="num">Ending capital</th><th className="num">Contributions</th>
                      <th className="num">Distributions</th><th /></tr>
                  </thead>
                  <tbody>
                    {detail.statements.map((s) => (
                      <StatementRow key={s.id} s={s} holdings={holdings} selected={isSel('statement', s.id)}
                        onSelect={(r) => selectRow('statement', r)}
                        rejecting={rejecting?.kind === 'statement' && rejecting.id === s.id}
                        setRejecting={(on) => setRejecting(on ? { kind: 'statement', id: s.id } : null)}
                        act={act} busy={busy} />
                    ))}
                  </tbody>
                </table>
              )}

              {rows.length === 0 && (
                <Empty>No draft rows for this document. {detail.status === 'rejected'
                  ? 'It was not imported; see the alerts above.'
                  : 'Resolve the alerts above, then reprocess it, or upload a corrected file.'}</Empty>
              )}

              {preview.draftCount > 0 && !confirming && (
                <p>
                  <button className="approve-all" disabled={busy} data-testid="approve-all" onClick={() => setConfirming(true)}>
                    Approve all valid
                  </button>{' '}
                  <span className="muted">Shortcuts: click a row, then <kbd>a</kbd> approve, <kbd>r</kbd> reject, <kbd>j</kbd>/<kbd>k</kbd> move.</span>
                </p>
              )}
              {confirming && <ApproveAllConfirm preview={preview} busy={busy} onConfirm={approveAll} onCancel={() => setConfirming(false)} />}
            </>
          )}
        </section>
      </div>
    </div>
  )
}
