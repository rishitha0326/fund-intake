// Review page wording and state, as pure functions (unit-tested in Review.test.jsx).
// The backend stores alert messages written for developers ("POST /documents/4/reprocess",
// "at step queued"); staff see plain language instead. Nothing here changes data.
import { docTypeLabel } from '../api.js'

export const STEP_LABELS = {
  queued: 'waiting to start',
  extract_text: 'reading the PDF',
  classify: 'identifying the document type',
  extract_fields: 'extracting fields',
  validate: 'checking the values',
  match: 'matching to a fund and investor',
  index: 'indexing for search',
  create_drafts: 'creating draft rows',
  finish: 'finishing',
}

export function stepLabel(step) {
  if (!step) return STEP_LABELS.queued
  return STEP_LABELS[step] ?? step.replace(/_/g, ' ')
}

/**
 * Rewrites a stored alert message for staff: no API paths, readable step names,
 * no leading "<filename>: " (the page already names the document).
 */
export function plainAlertMessage(message, filename) {
  if (!message) return ''
  let m = message
  if (filename && m.startsWith(`${filename}: `)) m = m.slice(filename.length + 2)
  m = m
    // "Reprocess to retry (POST /documents/4/reprocess)." -> "Reprocess to try again."
    .replace(/\s*\((?:POST|GET|PATCH)\s+\/[^)]*\)/g, '')
    // "...; retry with POST /documents/4/extract or /reprocess." and "Retry with POST ...".
    .replace(/[;,.]?\s*retry with POST \/documents\/\d+\/\w+(?: or \/\w+)?\.?/gi, '. Reprocess to try again.')
    .replace(/Override again with a round_id\./g, 'Pick a round for the draft rows.')
    .replace(/(?:POST|GET|PATCH) \/[\w/{}.-]+/g, 'the app')
    .replace(/Reprocess to retry/g, 'Reprocess to try again')
    .replace(/\s*\((?:capital_call|distribution|capital_account_statement)\)/g, '')
    .replace(/interrupted at step ([a-z_]+) before it finished/g, (_, st) => `interrupted while ${stepLabel(st)}, before it finished`)
    .replace(/\bat step ([a-z_]+)/g, (_, st) => `while ${stepLabel(st)}`)
    // Matching detail: keep the closest name, drop scores, ids and candidate lists.
    .replace(/No (fund|investor) scored \d+ or more \(best (.+?) at \d+\)\./g, 'No close match among known $1s (closest: $2).')
    .replace(/\s*Searched among (?:all investors|the fund's holders)\./g, '')
    .replace(/\s*Candidates: .*$/s, '')
    .replace(/\s*\((?:id|score) [^)]*\)/g, '')
    // Validation: "notice_date: notice_date 2027-01-15 is after ..." -> "Notice date 2027-01-15 is after ..."
    .replace(/^([a-z]+(?:_[a-z]+)+): \1\b/, '$1')
    .replace(/\b([a-z]+(?:_[a-z]+)*_(?:date|amount|name|number|capital|to_date|items))\b/g, (f) => f.replace(/_/g, ' '))
    .replace(/\.\s*\./g, '.')
    .replace(/\s{2,}/g, ' ')
    .trim()
  return m.charAt(0).toUpperCase() + m.slice(1)
}

export const draftCount = (d) => (d.draft_transaction_count ?? 0) + (d.draft_statement_count ?? 0)

const REPROCESS_TYPES = ['pipeline_interrupted', 'pipeline_error', 'classification_failed', 'extraction_failed']
const MATCH_TYPES = ['fund_unmatched', 'fund_ambiguous', 'investor_unmatched', 'investor_ambiguous',
  'identity_conflict', 'holding_not_found', 'round_unmatched', 'round_conflict']

function types(d) {
  if (d.open_alert_types) return d.open_alert_types
  if (d.alerts) return [...new Set(d.alerts.map((a) => a.type))]
  return []
}

/** Which queue group a document belongs to: 'action', 'ready' or 'blocked'. */
export function queueGroup(d) {
  if (d.can_approve_all) return 'ready'
  if (draftCount(d) === 0) return 'blocked'
  return 'action'
}

export const GROUPS = [
  { key: 'action', label: 'Needs your action', hint: 'Drafts with alerts or missing a holding' },
  { key: 'ready', label: 'Ready to approve', hint: 'Drafts with nothing blocking them' },
  { key: 'blocked', label: 'Blocked', hint: 'No drafts yet: reprocess or upload a new file' },
]

/** Whether reprocessing is the suggested fix (the pipeline did not finish cleanly). */
export function suggestsReprocess(d) {
  const t = types(d)
  return t.some((x) => REPROCESS_TYPES.includes(x)) || Boolean(d.pipeline_error)
    || (draftCount(d) === 0 && d.status !== 'rejected' && d.status !== 'completed')
}

/**
 * One sentence saying what the reviewer should do next. tone: 'error' | 'warn' | 'ok' | 'info'.
 */
export function nextAction(d) {
  const t = types(d)
  const drafts = draftCount(d)
  const has = (x) => t.includes(x)
  if (d.status === 'rejected')
    return { tone: 'error', text: 'Not imported: this is not a capital call, distribution or statement. Upload the right file instead.' }
  if (has('pipeline_interrupted'))
    return { tone: 'error', text: 'Processing was interrupted before it finished. Reprocess to try again.' }
  if (has('pipeline_error') || d.pipeline_error)
    return { tone: 'error', text: 'Processing stopped with an error. Reprocess to try again.' }
  if (has('classification_failed'))
    return { tone: 'error', text: 'Classification failed. Reprocess to try again.' }
  if (has('low_confidence_classification'))
    return { tone: 'warn', text: `Unsure this is a ${docTypeLabel(d.doc_type).toLowerCase()}. Check the PDF, then resolve the alert or reprocess.` }
  if (has('extraction_failed'))
    return { tone: 'error', text: 'Fields could not be extracted. Reprocess to try again, or upload a clearer file.' }
  if (d.status === 'completed')
    return { tone: 'ok', text: 'Fully reviewed. Nothing left to do.' }
  if (drafts === 0) {
    if (!d.doc_type) return { tone: 'error', text: 'Not classified yet. Reprocess to try again.' }
    return { tone: 'error', text: 'No draft rows were created. Check the alerts, then reprocess or upload a corrected file.' }
  }
  if ((d.unresolved_error_count ?? 0) > 0)
    return { tone: 'error', text: `Resolve ${d.unresolved_error_count === 1 ? 'the error alert' : `${d.unresolved_error_count} error alerts`} before approving.` }
  if ((d.unassigned_draft_count ?? 0) > 0 || t.some((x) => MATCH_TYPES.includes(x)))
    return { tone: 'warn', text: 'Assign a holding (and round) to the drafts, then approve.' }
  if (t.length > 0)
    return { tone: 'warn', text: 'Check the warnings, then approve the drafts.' }
  return { tone: 'ok', text: `Ready: check ${drafts === 1 ? 'the draft row' : `the ${drafts} draft rows`} against the PDF and approve.` }
}

/**
 * The document's progress: uploaded, classified, extracted, validated, matched, drafted, posted.
 * Each step is 'done', 'stopped' (the first step not done, when nothing is running) or 'todo'.
 */
export const STEPS = [
  ['uploaded', 'Uploaded'], ['classified', 'Classified'], ['extracted', 'Extracted'], ['validated', 'Validated'],
  ['matched', 'Matched'], ['drafted', 'Drafted'], ['posted', 'Posted'],
]

export function docSteps(review, doc, running = false) {
  const txns = review?.transactions ?? []
  const stmts = review?.statements ?? []
  const rows = [...txns, ...stmts]
  const done = {
    uploaded: true,
    classified: Boolean(review?.doc_type) && review.doc_type !== 'unsupported',
    extracted: Boolean(doc?.extraction),
    validated: Boolean(doc?.validated_at),
    matched: Boolean(doc?.matched_at) && review?.holding_id != null,
    drafted: rows.length > 0,
    posted: rows.length > 0 && rows.every((r) => r.status !== 'draft') && rows.some((r) => r.status === 'posted'),
  }
  let stopped = false
  return STEPS.map(([key, label]) => {
    if (done[key]) return { key, label, state: 'done' }
    if (!stopped) {
      stopped = true
      // Waiting on a reviewer is not a failure: drafts exist, posting is next.
      if (key === 'posted') return { key, label, state: 'next' }
      return { key, label, state: running ? 'running' : 'stopped' }
    }
    return { key, label, state: 'todo' }
  })
}

// Extraction values come as {value, confidence, page}; tolerate a flat shape too.
export function extractedValue(extraction, key) {
  if (!extraction) return null
  const f = extraction[key] ?? extraction.fields?.[key]
  if (f && typeof f === 'object' && 'value' in f) return f.value
  return f ?? null
}

const AMOUNT_FIELDS = {
  capital_call: ['total_called_amount', 'Called'],
  distribution: ['gross_distribution_amount', 'Gross distribution'],
  capital_account_statement: ['ending_capital_amount', 'Ending capital'],
}

/** Fund, investor, amount and date for the summary header, from the match first, then the extraction. */
export function docSummary(review, doc, holdings) {
  const ext = doc?.extraction
  const holding = holdings.find((h) => h.id === review?.holding_id)
  const [amountKey, amountLabel] = AMOUNT_FIELDS[review?.doc_type] ?? [null, 'Amount']
  const dateKey = { capital_call: 'notice_date', distribution: 'payment_date', capital_account_statement: 'as_of_date' }[review?.doc_type]
  return {
    fund: holding?.fund_name ?? extractedValue(ext, 'fund_name'),
    investor: holding?.investor_name ?? extractedValue(ext, 'investor_name'),
    matched: Boolean(holding),
    amount: amountKey ? extractedValue(ext, amountKey) : null,
    amountLabel,
    currency: holding?.currency ?? extractedValue(ext, 'currency') ?? 'USD',
    date: dateKey ? extractedValue(ext, dateKey) : null,
  }
}

const UNITS = [['day', 86400], ['hour', 3600], ['minute', 60]]

/** "3 hours ago", "just now"; now is injectable for tests. */
export function timeAgo(date, now = new Date()) {
  if (!date) return ''
  const s = Math.max(0, (now - date) / 1000)
  for (const [unit, secs] of UNITS) {
    const n = Math.floor(s / secs)
    if (n >= 1) return `${n} ${unit}${n === 1 ? '' : 's'} ago`
  }
  return 'just now'
}
