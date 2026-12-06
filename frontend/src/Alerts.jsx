// Part 11: alerts page. Unresolved alerts with plain-words types, filters by
// severity and document type, grouping when a document has more than five, and
// resolved alerts under a "Show resolved" toggle.
import { useMemo, useState } from 'react'
import { alertLabel, docTypeLabel, notifyChanged, request, useApi, useReviewer, utcDate } from './api.js'
import { Async, Empty } from './ui.jsx'

const GROUP_OVER = 5
const SEVERITY = {
  error: { icon: '✕', label: 'Error' },
  warning: { icon: '⚠', label: 'Warning' },
  info: { icon: 'ℹ', label: 'Info' },
}

function Severity({ value }) {
  const s = SEVERITY[value] ?? { icon: '', label: value }
  return <span className={`sev sev-${value}`} data-testid="alert-severity"><span aria-hidden="true">{s.icon}</span> {s.label}</span>
}

function DocLink({ doc, id }) {
  if (id == null) return <span className="muted">—</span>
  return <a href={`#/review/${id}`} data-testid="alert-document">{doc ? doc.filename : `Document #${id}`}</a>
}

function AlertRow({ a, doc, showDoc, onResolve, busy, resolved }) {
  return (
    <tr data-testid={resolved ? 'resolved-alert-row' : 'alert-row'} data-alert-id={a.id} data-type={a.type}
      data-document-id={a.document_id ?? ''}>
      <td><Severity value={a.severity} /></td>
      <td data-testid="alert-type">{alertLabel(a.type)}</td>
      {showDoc && <td><DocLink doc={doc} id={a.document_id} /></td>}
      <td className="message">{a.message}</td>
      <td>
        {resolved ? (
          <span className="muted" data-testid="alert-resolved-by">
            ✓ Resolved{a.resolved_by ? ` by ${a.resolved_by}` : ''} {utcDate(a.resolved_at)?.toLocaleString()}
          </span>
        ) : (
          <button onClick={() => onResolve(a)} disabled={busy} data-testid="alert-resolve">Resolve</button>
        )}
      </td>
    </tr>
  )
}

// Rows for one table: documents with more than five alerts get a header row.
function AlertRows({ alerts, docs, onResolve, busy, resolved }) {
  const byDoc = new Map()
  for (const a of alerts) byDoc.set(a.document_id, [...(byDoc.get(a.document_id) ?? []), a])
  const flat = alerts.filter((a) => (byDoc.get(a.document_id)?.length ?? 0) <= GROUP_OVER || a.document_id == null)
  const groups = [...byDoc.entries()].filter(([id, list]) => id != null && list.length > GROUP_OVER)
  return (
    <>
      {groups.map(([id, list]) => (
        <GroupRows key={`g${id}`} id={id} list={list} doc={docs[id]} onResolve={onResolve} busy={busy} resolved={resolved} />
      ))}
      {flat.map((a) => <AlertRow key={a.id} a={a} doc={docs[a.document_id]} showDoc onResolve={onResolve} busy={busy} resolved={resolved} />)}
    </>
  )
}

function GroupRows({ id, list, doc, onResolve, busy, resolved }) {
  const [open, setOpen] = useState(true)
  return (
    <>
      <tr className="group-row" data-testid="alert-group" data-document-id={id}>
        <td colSpan={5}>
          <button className="link" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? '▾' : '▸'}</button>{' '}
          <DocLink doc={doc} id={id} /> <span className="muted">· {list.length} alerts</span>
        </td>
      </tr>
      {open && list.map((a) => (
        <tr key={a.id} data-testid={resolved ? 'resolved-alert-row' : 'alert-row'} data-alert-id={a.id} data-type={a.type}
          data-document-id={a.document_id} className="grouped">
          <td><Severity value={a.severity} /></td>
          <td data-testid="alert-type">{alertLabel(a.type)}</td>
          <td className="muted">(same document)</td>
          <td className="message">{a.message}</td>
          <td>{resolved
            ? <span className="muted" data-testid="alert-resolved-by">✓ Resolved{a.resolved_by ? ` by ${a.resolved_by}` : ''}</span>
            : <button onClick={() => onResolve(a)} disabled={busy} data-testid="alert-resolve">Resolve</button>}</td>
        </tr>
      ))}
    </>
  )
}

export default function Alerts() {
  const reviewer = useReviewer()
  const [severity, setSeverity] = useState('')
  const [docType, setDocType] = useState('')
  const [showResolved, setShowResolved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(null)
  const q = useApi(`/alerts?include_resolved=true${severity ? `&severity=${severity}` : ''}`)
  const docsQ = useApi('/documents')

  const docs = useMemo(() => Object.fromEntries((docsQ.data ?? []).map((d) => [d.id, d])), [docsQ.data])

  const onResolve = async (a) => {
    if (!reviewer) {
      setMessage({ error: 'Enter your name in the top bar first. It is recorded with the resolution.' })
      return
    }
    setBusy(true)
    try {
      await request('POST', `/alerts/${a.id}/resolve`)
      setMessage({ ok: `Resolved “${alertLabel(a.type)}”. It is listed under Show resolved.` })
      q.reload()
      notifyChanged()
    } catch (e) {
      setMessage({ error: `Could not resolve the alert. ${e.detail || e.message}` })
    } finally {
      setBusy(false)
    }
  }

  const filterType = (list) => (docType ? list.filter((a) => docs[a.document_id]?.doc_type === docType) : list)

  return (
    <>
      <h1>Alerts</h1>
      <div className="filters" data-testid="alert-filters">
        <label>Severity{' '}
          <select value={severity} onChange={(e) => setSeverity(e.target.value)} data-testid="filter-severity">
            <option value="">All</option>
            <option value="error">Error</option>
            <option value="warning">Warning</option>
            <option value="info">Info</option>
          </select>
        </label>
        <label>Document type{' '}
          <select value={docType} onChange={(e) => setDocType(e.target.value)} data-testid="filter-doctype">
            <option value="">All</option>
            {['capital_call', 'distribution', 'capital_account_statement', 'unsupported'].map((t) => (
              <option key={t} value={t}>{docTypeLabel(t)}</option>
            ))}
          </select>
        </label>
        <label>
          <input type="checkbox" checked={showResolved} onChange={(e) => setShowResolved(e.target.checked)}
            data-testid="show-resolved" /> Show resolved
        </label>
      </div>
      {!reviewer && <p className="banner" data-testid="reviewer-needed">⚠ Enter your name in the top bar to resolve alerts.</p>}
      {message?.error && <p className="banner banner-error" role="alert" data-testid="alerts-error">✕ {message.error}</p>}
      {message?.ok && <p className="notice" role="status" data-testid="alerts-message">✓ {message.ok}</p>}

      <Async q={q} what="alerts">
        {(all) => {
          const open = filterType(all.filter((a) => !a.resolved_at))
          const done = filterType(all.filter((a) => a.resolved_at))
          return (
            <>
              {open.length === 0 ? (
                <Empty>No unresolved alerts{severity || docType ? ' match these filters' : ''}. New ones appear here when an upload needs attention.</Empty>
              ) : (
                <table data-testid="alerts-table">
                  <thead><tr><th>Severity</th><th>Type</th><th>Document</th><th>Message</th><th /></tr></thead>
                  <tbody><AlertRows alerts={open} docs={docs} onResolve={onResolve} busy={busy} /></tbody>
                </table>
              )}
              {showResolved && (
                <section data-testid="resolved-section">
                  <h2>Resolved</h2>
                  {done.length === 0 ? <Empty testid="resolved-empty">No resolved alerts yet.</Empty> : (
                    <table data-testid="resolved-table">
                      <thead><tr><th>Severity</th><th>Type</th><th>Document</th><th>Message</th><th>Resolved</th></tr></thead>
                      <tbody><AlertRows alerts={done} docs={docs} resolved /></tbody>
                    </table>
                  )}
                </section>
              )}
            </>
          )
        }}
      </Async>
    </>
  )
}
