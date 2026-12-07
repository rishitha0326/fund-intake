// Part 11: the one API client. Every request in the app goes through here.
// Writes (anything but GET) send X-Reviewer from localStorage. Errors come back
// as ApiError with a consistent, plain-words message for 400, 409, 422 and 5xx.
import { useCallback, useEffect, useState } from 'react'

// Set VITE_API_URL at build time (the E2E tests build against port 8001).
export const API = (import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')

export const REVIEWER_KEY = 'fundIntake.reviewer'
const REVIEWER_EVENT = 'fundintake:reviewer'
const REFRESH_EVENT = 'fundintake:refresh'

export function getReviewer() {
  return localStorage.getItem(REVIEWER_KEY) || ''
}

export function setReviewer(name) {
  const clean = name.trim()
  if (clean) localStorage.setItem(REVIEWER_KEY, clean)
  else localStorage.removeItem(REVIEWER_KEY)
  window.dispatchEvent(new Event(REVIEWER_EVENT))
}

export function useReviewer() {
  const [name, setName] = useState(getReviewer)
  useEffect(() => {
    const on = () => setName(getReviewer())
    window.addEventListener(REVIEWER_EVENT, on)
    window.addEventListener('storage', on)
    return () => {
      window.removeEventListener(REVIEWER_EVENT, on)
      window.removeEventListener('storage', on)
    }
  }, [])
  return name
}

// Tell other parts of the page (nav badge, lists) that data changed.
export function notifyChanged() {
  window.dispatchEvent(new Event(REFRESH_EVENT))
}

export function useOnChanged(callback) {
  useEffect(() => {
    window.addEventListener(REFRESH_EVENT, callback)
    return () => window.removeEventListener(REFRESH_EVENT, callback)
  }, [callback])
}

export class ApiError extends Error {
  constructor(status, detail, body) {
    super(friendlyMessage(status, detail))
    this.status = status
    this.detail = detail
    this.body = body
  }
}

function detailText(body) {
  const d = body?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d)) return d.map((e) => `${(e.loc ?? []).slice(1).join('.') || 'value'}: ${e.msg}`).join('; ')
  return ''
}

export function friendlyMessage(status, detail) {
  if (status === 0) return `Could not reach the server. Is the backend running? (${detail})`
  if (status === 400) return `Request not accepted: ${detail || 'missing or invalid input'}.`
  if (status === 404) return `Not found: ${detail || 'this item no longer exists'}.`
  if (status === 409) return `Not allowed right now: ${detail || 'the item changed or is already done'}.`
  if (status === 422) return `Check the input: ${detail || 'some values are not valid'}.`
  if (status >= 500) return `Server error (${status}). Try again; if it keeps happening, check the backend log.`
  return `Unexpected response (HTTP ${status})${detail ? `: ${detail}` : ''}.`
}

/**
 * request('GET', '/documents') -> parsed JSON.
 * Options: body (JSON), form (FormData), okStatuses (extra statuses returned
 * as {status, body} instead of thrown, e.g. [409] for duplicate uploads).
 */
export async function request(method, path, { body, form, okStatuses = [] } = {}) {
  const headers = {}
  if (method !== 'GET') {
    const reviewer = getReviewer()
    if (reviewer) headers['X-Reviewer'] = reviewer
  }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let r
  try {
    r = await fetch(`${API}${path}`, {
      method,
      headers,
      body: form ?? (body === undefined ? undefined : JSON.stringify(body)),
    })
  } catch (e) {
    throw new ApiError(0, e.message, null)
  }
  let data = null
  try {
    data = await r.json()
  } catch {
    data = null
  }
  if (okStatuses.includes(r.status)) return { status: r.status, body: data }
  if (!r.ok) throw new ApiError(r.status, detailText(data), data)
  return data
}

export const get = (path) => request('GET', path)
export const post = (path, body) => request('POST', path, { body })
export const patch = (path, body) => request('PATCH', path, { body })

export const fileUrl = (id, page = 1) => `${API}/documents/${id}/file#page=${page}`

/** {data, error, loading, reload} for a GET path. path null skips the fetch. */
export function useApi(path) {
  const [state, setState] = useState({ data: null, error: null, loading: path != null })
  const [tick, setTick] = useState(0)
  const reload = useCallback(() => setTick((t) => t + 1), [])
  useEffect(() => {
    if (path == null) return undefined
    let live = true
    setState((s) => ({ ...s, loading: true }))
    get(path)
      .then((data) => live && setState({ data, error: null, loading: false }))
      .catch((e) => live && setState({ data: null, error: e.message, loading: false }))
    return () => { live = false }
  }, [path, tick])
  return { ...state, reload }
}

// SQLite timestamps come back without a zone; they are UTC.
export function utcDate(s) {
  if (!s) return null
  return new Date(/(Z|[+-]\d\d:?\d\d)$/.test(s) ? s : `${s}Z`)
}

export function money(value, currency) {
  if (value === null || value === undefined) return '—'
  const n = Number(value)
  try {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency: currency || 'USD' }).format(n)
  } catch {
    return `${currency ?? ''} ${n.toFixed(2)}`
  }
}

// Plain-words names for alert types (Alerts page, review banner, upload rows).
export const ALERT_LABELS = {
  duplicate_document: 'Duplicate upload',
  unsupported_document: 'Unsupported document',
  low_confidence_classification: 'Unsure of document type',
  classification_failed: 'Could not classify',
  extraction_failed: 'Could not extract fields',
  fund_unmatched: 'Fund not recognized',
  fund_ambiguous: 'Fund matches more than one',
  investor_unmatched: 'Investor not recognized',
  investor_ambiguous: 'Investor matches more than one',
  identity_conflict: 'Account and name disagree',
  holding_not_found: 'Investor does not hold this fund',
  round_unmatched: 'Round missing',
  round_conflict: 'Round date conflict',
  pipeline_error: 'Processing error',
  pipeline_interrupted: 'Processing interrupted',
  draft_not_created: 'Row could not be drafted',
  low_confidence_field: 'Low-confidence field',
  future_date: 'Date in the future',
  call_total_mismatch: 'Call total does not add up',
}

export function alertLabel(type) {
  if (ALERT_LABELS[type]) return ALERT_LABELS[type]
  const words = type.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export const DOC_TYPE_LABELS = {
  capital_call: 'Capital call',
  distribution: 'Distribution',
  capital_account_statement: 'Statement',
  unsupported: 'Unsupported',
}

export const docTypeLabel = (t) => (t ? DOC_TYPE_LABELS[t] ?? t : 'Unclassified')

export const STATUS_LABELS = {
  uploaded: 'Uploaded',
  processing: 'Processing',
  needs_review: 'Needs review',
  completed: 'Completed',
  rejected: 'Rejected',
}
