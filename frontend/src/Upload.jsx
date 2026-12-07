// Part 11: upload with live status. Files go up one after another; each 202 is
// then polled every 2 s until the pipeline finishes, the document is rejected,
// or 60 s pass.
import { useEffect, useRef, useState } from 'react'
import { alertLabel, docTypeLabel, get, notifyChanged, request, useApi, useReviewer, utcDate } from './api.js'
import { Async, StatusBadge } from './ui.jsx'

export const STEP_LABELS = {
  queued: 'Queued',
  extract_text: 'Reading text',
  classify: 'Classifying',
  extract_fields: 'Extracting fields',
  validate: 'Validating',
  match: 'Matching',
  index: 'Indexing',
  create_drafts: 'Creating drafts',
  finish: 'Done',
}

const POLL_MS = 2000
const GIVE_UP_MS = 60000

const isPdf = (f) => f.type === 'application/pdf' || /\.pdf$/i.test(f.name)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let nextKey = 1

// The final line for a finished (or rejected) document.
async function finalResult(doc) {
  const review = await get(`/documents/${doc.id}/review`)
  const alerts = review.alerts
  const drafts = review.draft_transaction_count + review.draft_statement_count
  const reviewLink = { href: `#/review/${doc.id}`, text: 'Open in Review' }
  if (doc.status === 'rejected') {
    const why = alerts.find((a) => a.type === 'unsupported_document') ?? alerts[0]
    return {
      kind: 'rejected',
      text: 'Not imported',
      detail: why ? why.message : doc.classification_reason || doc.pipeline_stop_reason || 'Rejected',
    }
  }
  if (alerts.length === 0 && (doc.status === 'completed' || drafts > 0)) {
    return { kind: 'ready', text: 'Ready for review', detail: `${drafts} draft row${drafts === 1 ? '' : 's'}`, link: reviewLink }
  }
  const kinds = [...new Set(alerts.map((a) => alertLabel(a.type)))].join(', ')
  return {
    kind: 'needs_review',
    text: 'Needs review',
    detail: `${alerts.length} alert${alerts.length === 1 ? '' : 's'}${kinds ? `: ${kinds}` : ''}`,
    link: reviewLink,
  }
}

function UploadRow({ row }) {
  const r = row.result
  return (
    <tr data-testid="upload-row" data-filename={row.name} data-state={r ? r.kind : row.phase}>
      <td className="filename" data-testid="upload-filename">{row.name}</td>
      <td data-testid="upload-status">
        {!r && <span className="spinner" aria-hidden="true" />} {row.label}
      </td>
      <td data-testid="upload-result">
        {r && (
          <>
            <strong className={`result result-${r.kind}`}>
              <span aria-hidden="true">{{ ready: '✓', needs_review: '⚠', rejected: '✕', duplicate: '↺', invalid: '✕', timeout: '…' }[r.kind]}</span>{' '}
              <span data-testid="upload-result-text">{r.text}</span>
            </strong>
            {r.detail && <span className="muted" data-testid="upload-result-detail"> · {r.detail}</span>}
            {r.link && <> · <a href={r.link.href} data-testid="upload-result-link">{r.link.text}</a></>}
          </>
        )}
      </td>
    </tr>
  )
}

function RecentDocuments({ refreshKey }) {
  const q = useApi('/documents')
  const { reload } = q
  useEffect(() => { if (refreshKey) reload() }, [refreshKey, reload])
  return (
    <Async q={q} what="documents"
      empty="No documents yet. Upload a capital call, distribution, or statement to start.">
      {(docs) => (
        <table data-testid="documents-table">
          <thead><tr><th>Filename</th><th>Type</th><th>Status</th><th>Uploaded</th></tr></thead>
          <tbody>
            {docs.slice(0, 25).map((d) => (
              <tr key={d.id}>
                <td><a href={`#/review/${d.id}`}>{d.filename}</a></td>
                <td>{docTypeLabel(d.doc_type)}</td>
                <td><StatusBadge status={d.status} /></td>
                <td>{utcDate(d.created_at)?.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Async>
  )
}

export default function Upload() {
  const [rows, setRows] = useState([])
  const [dragging, setDragging] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const [needName, setNeedName] = useState(false)
  const reviewer = useReviewer()
  const queue = useRef(Promise.resolve())
  const alive = useRef(true)
  const inputRef = useRef(null)

  useEffect(() => () => { alive.current = false }, [])

  const update = (key, patch) => {
    if (alive.current) setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)))
  }

  const poll = async (key, id) => {
    const started = Date.now()
    while (alive.current) {
      let doc
      try {
        doc = await get(`/documents/${id}`)
      } catch (e) {
        update(key, { label: `Could not check status: ${e.message}` })
        doc = null
      }
      if (doc) {
        update(key, { label: STEP_LABELS[doc.pipeline_step] ?? (doc.pipeline_step || 'Queued') })
        if (doc.pipeline_finished_at || doc.status === 'rejected') {
          try {
            update(key, { label: 'Done', result: await finalResult(doc) })
          } catch (e) {
            update(key, { label: 'Done', result: { kind: 'needs_review', text: 'Needs review', detail: e.message } })
          }
          notifyChanged()
          setRefreshKey((k) => k + 1)
          return
        }
      }
      if (Date.now() - started >= GIVE_UP_MS) {
        update(key, { result: { kind: 'timeout', text: 'Still processing. Check the Review page later', link: { href: '#/review', text: 'Review' } } })
        return
      }
      await sleep(POLL_MS)
    }
  }

  const uploadOne = async (key, file) => {
    update(key, { phase: 'uploading', label: 'Uploading' })
    const form = new FormData()
    form.append('file', file)
    let res
    try {
      res = await request('POST', '/documents', { form, okStatuses: [202, 409, 422] })
    } catch (e) {
      update(key, { label: 'Upload failed', result: { kind: 'invalid', text: 'Upload failed', detail: e.message } })
      return
    }
    if (res.status === 409) {
      const id = res.body.existing_document_id
      update(key, { label: 'Duplicate', result: { kind: 'duplicate', text: 'Already uploaded', link: { href: `#/review/${id}`, text: `Existing document #${id}` } } })
      notifyChanged()
      return
    }
    if (res.status === 422) {
      update(key, { label: 'Rejected', result: { kind: 'invalid', text: 'Not accepted', detail: res.body?.detail ?? 'Invalid file' } })
      return
    }
    update(key, { phase: 'processing', label: 'Queued', documentId: res.body.id })
    setRefreshKey((k) => k + 1)
    poll(key, res.body.id) // polling runs alongside the next upload; the uploads themselves stay sequential
  }

  const addFiles = (fileList) => {
    // Every write needs X-Reviewer (Part 15), uploads included.
    if (!reviewer) {
      setNeedName(true)
      return
    }
    setNeedName(false)
    const files = [...fileList]
    const added = files.map((f) => ({
      key: nextKey++, name: f.name, file: f, phase: 'waiting',
      label: isPdf(f) ? 'Waiting' : 'Skipped',
      result: isPdf(f) ? null : { kind: 'invalid', text: 'Not a PDF', detail: 'Only .pdf files are accepted' },
    }))
    setRows((rs) => [...added, ...rs])
    for (const row of added.filter((r) => !r.result)) {
      queue.current = queue.current.then(() => uploadOne(row.key, row.file))
    }
  }

  const onDrop = (e) => {
    e.preventDefault()
    setDragging(false)
    addFiles(e.dataTransfer.files)
  }

  return (
    <>
      <h1>Upload</h1>
      {needName && !reviewer && <p className="banner banner-error" role="alert" data-testid="upload-reviewer-needed">✕ Enter your name in the top bar first. It is recorded with each upload.</p>}
      <div
        className={`dropzone ${dragging ? 'dropzone-active' : ''}`}
        data-testid="dropzone"
        onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => inputRef.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') inputRef.current?.click() }}
      >
        <strong>Drop PDFs here</strong> or <span className="link">choose files</span>
        <div className="muted">Capital call notices, distribution notices and capital account statements. PDF only, up to 25 MB each.</div>
        <input ref={inputRef} type="file" accept=".pdf,application/pdf" multiple hidden data-testid="file-input"
          onChange={(e) => { addFiles(e.target.files); e.target.value = '' }} />
      </div>

      {rows.length > 0 && (
        <table className="uploads" data-testid="upload-table">
          <thead><tr><th>File</th><th>Status</th><th>Result</th></tr></thead>
          <tbody>{rows.map((r) => <UploadRow key={r.key} row={r} />)}</tbody>
        </table>
      )}

      <h2>Recent documents</h2>
      <RecentDocuments refreshKey={refreshKey} />
    </>
  )
}
